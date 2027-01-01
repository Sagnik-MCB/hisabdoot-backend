"""
Calculation engine — mirrors the prototype's JavaScript engine exactly.
All amounts are in paise (integer). Dates are ISO strings "YYYY-MM-DD".
"""
import hashlib
from contextlib import contextmanager
from typing import List, Dict, Optional, Tuple
from datetime import date, datetime, timedelta, timezone
import calendar
from fractions import Fraction

from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

from app.models.plan import MonthlyPlan, PlanItem, PlanChange
from app.models.transaction import Transaction
from app.core.security import new_id


# ── date helpers ──────────────────────────────────────────────────────────────

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST; no tzdata needed


def today_str() -> str:
    """Today in India. The server runs in UTC, so date.today() is wrong until 05:30 IST."""
    return datetime.now(IST).date().isoformat()

def mk_of(d: str) -> str:
    return d[:7]

def days_in(mk: str) -> int:
    y, m = int(mk[:4]), int(mk[5:7])
    return calendar.monthrange(y, m)[1]

def add_days(d: str, n: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()

def add_month(mk: str, n: int) -> str:
    y, m = int(mk[:4]), int(mk[5:7])
    total = y * 12 + (m - 1) + n
    ny, nm = total // 12, total % 12 + 1
    return f"{ny:04d}-{nm:02d}"

MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]

def d_label(d: str) -> str:
    dt = date.fromisoformat(d)
    return f"{dt.day} {MONTHS[dt.month - 1]}"

def m_label(mk: str) -> str:
    return f"{MONTHS[int(mk[5:7]) - 1]} {mk[:4]}"


# ── rounding ──────────────────────────────────────────────────────────────────

def round_half_up(v) -> int:
    """Round an int / Fraction to the nearest integer paise, halves away from zero."""
    f = Fraction(v)
    if f >= 0:
        return int((f + Fraction(1, 2)) // 1)
    return -int((-f + Fraction(1, 2)) // 1)


# ── per-session read cache (HIS-97) ──────────────────────────────────────────
# One request recomputes ES, forecast, alerts and pending changes, and each of those asked the
# database for the same month's entries again (once per item). The rows are now read once per
# session and reused until anything is written: every flush, commit or rollback clears it.

REVEAL_KEY = "reveal_hidden"
SEL_KEY = "reveal_sel"   # None = everything; else (item ids, entry ids) the user chose to show
_CACHE_KEY = "calc_cache"


def revealing(db: Optional[Session]) -> bool:
    """Decision 07 Dec 2026: while the user shows hidden data (lock button, 1 minute), every
    figure is worked out as if nothing had ever been hidden. Set per request by
    app.core.deps.reveal_hidden (reads only) or by a report with hidden entries included."""
    return bool(db is not None and db.info.get(REVEAL_KEY))


@contextmanager
def unrevealed(db: Session):
    """Work something out as if hidden data were not shown (the saved, approvable view)."""
    old = db.info.get(REVEAL_KEY)
    db.info[REVEAL_KEY] = False
    try:
        yield
    finally:
        db.info[REVEAL_KEY] = old


def reveal_sel(db: Optional[Session]):
    """13 Dec 2026: the hidden items and entries the user picked to show, as (item ids,
    entry ids); None when everything is shown. Only matters while revealing."""
    return None if db is None else db.info.get(SEL_KEY)


def reveal_sig(db: Optional[Session]):
    """A hashable form of what is shown, for the read cache."""
    if not revealing(db):
        return False
    sel = reveal_sel(db)
    return True if sel is None else (frozenset(sel[0]), frozenset(sel[1]))


def shown(db: Optional[Session], txn_id: Optional[str] = None, item_id: Optional[str] = None) -> bool:
    """Whether a hidden entry (txn_id, with its item_id) or a hidden item (item_id) is shown:
    everything while revealing all, else only what the user picked. Picking an item shows
    its entries too."""
    if not revealing(db):
        return False
    sel = reveal_sel(db)
    if sel is None:
        return True
    return bool((item_id and item_id in sel[0]) or (txn_id and txn_id in sel[1]))


def hid(db: Optional[Session], flag) -> bool:
    """A hidden flag as the figures see it: never hidden while revealing everything."""
    return bool(flag) and not (revealing(db) and reveal_sel(db) is None)


def hid_item(db: Optional[Session], it) -> bool:
    """An item's hidden flag as the figures see it (shown items count as never hidden)."""
    return bool(it.hidden) and not shown(db, item_id=it.id)


def hid_txn(db: Optional[Session], t) -> bool:
    """An entry's own hidden flag as the figures see it."""
    return bool(t.hidden) and not shown(db, txn_id=t.id, item_id=t.item_id)


def _cache(db: Session) -> dict:
    if db.new or db.dirty or db.deleted:
        db.flush()   # unsaved edits must be visible; the flush also clears the cache
    return db.info.setdefault(_CACHE_KEY, {})


def _clear_cache(session, *_args) -> None:
    session.info.pop(_CACHE_KEY, None)


for _ev in ("after_flush", "after_commit", "after_rollback", "after_soft_rollback"):
    event.listen(Session, _ev, _clear_cache)


# ── plan / balance helpers (all scoped by user_id) ───────────────────────────

def get_plan(db: Session, user_id: str, mk: str) -> Optional[MonthlyPlan]:
    return db.query(MonthlyPlan).filter(MonthlyPlan.user_id == user_id,
                                        MonthlyPlan.month_key == mk).first()


def lock_plan(db: Session, plan: MonthlyPlan) -> None:
    """Hold the plan row until this request commits (Postgres SELECT ... FOR UPDATE), so two
    approvals of one month cannot both count the same change. A no-op on SQLite."""
    db.query(MonthlyPlan.id).filter(MonthlyPlan.id == plan.id).with_for_update().one()


def balances(db: Session, user_id: str, upto: Optional[str] = None) -> Dict[str, int]:
    """Every account's balance from one read of the entries (HIS-97). Hidden entries count
    nowhere (HIS-43)."""
    from app.models.account import Account
    c = _cache(db)
    key = ("bal", user_id, upto, reveal_sig(db))
    if key in c:
        return c[key]
    out = {a_id: (op or 0) for a_id, op in
           db.query(Account.id, Account.opening).filter(Account.user_id == user_id).all()}
    qq = db.query(Transaction.type, Transaction.amt, Transaction.acc, Transaction.to_acc,
                  Transaction.item_id, Transaction.id, Transaction.hidden
                  ).filter(Transaction.user_id == user_id)
    all_shown = revealing(db) and reveal_sel(db) is None
    if not revealing(db):
        qq = qq.filter(Transaction.hidden == False)  # noqa: E712
    if upto:
        qq = qq.filter(Transaction.date <= upto)
    hid_items = set() if all_shown else hidden_item_ids(db, user_id)
    for typ, amt, acc, to_acc, item_id, tid, t_hidden in qq.all():
        if not all_shown and (t_hidden or (item_id and item_id in hid_items)) \
                and not shown(db, tid, item_id):
            continue
        if typ == "income" and acc in out:
            out[acc] += amt
        elif typ == "expense" and acc in out:
            out[acc] -= amt
        elif typ == "transfer":
            if acc in out:
                out[acc] -= amt
            if to_acc in out:
                out[to_acc] += amt
    c[key] = out
    return out


def account_balance(db: Session, user_id: str, acc_id: str, upto: Optional[str] = None) -> int:
    return balances(db, user_id, upto).get(acc_id, 0)


def total_balance(db: Session, user_id: str, upto: Optional[str] = None) -> int:
    return sum(balances(db, user_id, upto).values())


def plan_month_balance(db: Session, user_id: str, mk: str) -> int:
    """HIS-29: money held when the month starts = every account up to the day before the 1st."""
    return total_balance(db, user_id, upto=add_days(f"{mk}-01", -1))


def money_in_hand(db: Session, user_id: str, mk: str, unlocked: bool) -> int:
    """31 Dec 2026: the money in hand a new plan starts with, as the Plan screen shows it.
    While the user shows hidden data (valid X-Unlock), the hidden entries they picked
    (X-Reveal) count too. The screen's figure and the new-plan check both use this one
    function, so a plan saved with Show hidden on no longer fails the check."""
    old = db.info.get(REVEAL_KEY)
    if unlocked:
        db.info[REVEAL_KEY] = True
    try:
        return plan_month_balance(db, user_id, mk)
    finally:
        db.info[REVEAL_KEY] = old


def hidden_start_delta(db: Session, user_id: str, mk: str, unlocked: Optional[bool] = None) -> int:
    """1 Jan 2027: how much the shown hidden entries before the month change the money held
    when it starts. A plan's M is saved without them (writes never count hidden data), and
    while hidden data is shown this is added back, so M matches the accounts both ways.
    `unlocked` None = as this request reads (revealing or not)."""
    if unlocked is None:
        unlocked = revealing(db)
    if not unlocked:
        return 0
    shown_bal = money_in_hand(db, user_id, mk, True)
    with unrevealed(db):
        raw = plan_month_balance(db, user_id, mk)
    return shown_bal - raw


def require_plan(db: Session, user_id: str, d: str) -> MonthlyPlan:
    """Decision 05 Dec 2026: no entry is saved in a month that has no plan."""
    from app.core.errors import ApiError
    plan = get_plan(db, user_id, mk_of(d))
    if not plan:
        raise ApiError(422, "no_plan_for_month", month=mk_of(d))
    return plan


# ── transaction queries ───────────────────────────────────────────────────────

def month_txns(db: Session, user_id: str, mk: str) -> List[Transaction]:
    c = _cache(db)
    key = ("month", user_id, mk)
    if key not in c:
        # a range instead of LIKE so the (user_id, date) index is used
        c[key] = db.query(Transaction).filter(
            Transaction.user_id == user_id,
            Transaction.date >= f"{mk}-01", Transaction.date <= f"{mk}-31",
        ).all()
    return c[key]


def hidden_item_ids(db: Session, user_id: str) -> set:
    c = _cache(db)
    key = ("hid", user_id)
    if key not in c:
        c[key] = {i for (i,) in db.query(PlanItem.id).filter(PlanItem.user_id == user_id,
                                                              PlanItem.hidden == True).all()}  # noqa: E712
    return c[key]


def counts(t: Transaction, hidden_items: set) -> bool:
    """HIS-43 (decision 06 Dec 2026): a hidden entry, or an entry of a hidden item, counts
    nowhere: not in balances, money in hand, ES, item spending, pending changes or alerts.
    While revealing (decision 07 Dec 2026) everything counts."""
    if shown(object_session(t), t.id, t.item_id):
        return True
    return not t.hidden and not (t.item_id and t.item_id in hidden_items)


def is_hidden(t: Transaction, db: Session) -> bool:
    """HD-05: a transaction is hidden when flagged, or when linked to a hidden plan item."""
    if t.hidden:
        return True
    if t.item_id:
        return t.item_id in hidden_item_ids(db, t.user_id)
    return False


def spent_txns(db: Session, user_id: str, mk: str, item_id: str) -> List[Transaction]:
    """Entries on an item in a month, from the cached month rows (HIS-97): expenses, and
    income received for the item (decision 13 Dec 2026), which counts against its spending
    like a refund. Sum them with sgn(). HIS-43: a hidden entry is not spending; entries
    recorded before the plan do not count."""
    c = _cache(db)
    key = ("spent", user_id, mk, reveal_sig(db))
    if key not in c:
        by_item: Dict[str, List[Transaction]] = {}
        for t in month_txns(db, user_id, mk):
            if (t.type in ("expense", "income") and t.item_id and not t.pre_plan
                    and not hid_txn(db, t)):
                by_item.setdefault(t.item_id, []).append(t)
        c[key] = by_item
    return list(c[key].get(item_id, []))


def sgn(t: Transaction) -> int:
    """An entry's effect on its item's spending: an expense adds, income received for the
    item takes away."""
    return -t.amt if t.type == "income" else t.amt


def spent(db: Session, user_id: str, mk: str, item_id: str) -> int:
    return sum(sgn(t) for t in spent_txns(db, user_id, mk, item_id))


def item_has_entries(db: Session, user_id: str, mk: str, item_id: str) -> bool:
    return bool(spent_txns(db, user_id, mk, item_id))


# ── committed / targets / ES formula ─────────────────────────────────────────

def commit(db: Session, user_id: str, mk: str, item: PlanItem) -> int:
    if item.removed or hid_item(db, item):
        return 0
    x = spent(db, user_id, mk, item.id)
    return x if item.done else max(item.E, x)


def saved_m(plan: MonthlyPlan) -> int:
    """Money in hand as saved with the plan. A later correction of M is a saving change (ES-13)."""
    return plan.M0 if plan.M0 is not None else plan.M


def start_es(plan: MonthlyPlan, db: Session = None) -> int:
    """HIS-43: a hidden item's estimate is left out, as if it was never set. 1 Jan 2027: M
    with the shown hidden entries before the month (hidden_start_delta)."""
    db = db or object_session(plan)
    m = saved_m(plan) + hidden_start_delta(db, plan.user_id, plan.month_key)
    return m - sum(i.plan_e or 0 for i in plan.items if not i.removed and not hid_item(db, i))


def hidden_keys(db: Optional[Session], plan: MonthlyPlan) -> set:
    """Pending/approved change keys that belong to something hidden now (HIS-43).
    Hiding takes its approved changes out of ES; unhiding brings them back. While revealing,
    nothing is hidden."""
    db_ = db or object_session(plan)
    if revealing(db_) and reveal_sel(db_) is None:
        return set()
    keys = {f"i:{it.id}" for it in plan.items if hid_item(db_, it)}
    if db is None:
        return keys | {c.key for c in plan.changes if c.hidden and c.key.startswith("t:")}
    hid_items = hidden_item_ids(db, plan.user_id)
    tids = {c.key[2:] for c in plan.changes if c.key.startswith("t:")}
    found = set()
    if tids:
        for t in db.query(Transaction).filter(Transaction.user_id == plan.user_id,
                                              Transaction.id.in_(tids)).all():
            found.add(t.id)
            if not counts(t, hid_items):
                keys.add(f"t:{t.id}")
    for t in month_txns(db, plan.user_id, plan.month_key):
        if not counts(t, hid_items):
            keys.add(f"t:{t.id}")
    # An approved change of a deleted entry keeps the hidden state it was approved with.
    keys |= {c.key for c in plan.changes
             if c.key.startswith("t:") and c.key[2:] not in found and c.hidden}
    return keys


def pending_picked(db: Session, user_id: str, key: str) -> bool:
    """Whether a hidden pending change belongs to a hidden thing the user picked to show."""
    if key.startswith("i:"):
        return shown(db, item_id=key[2:])
    if key.startswith("t:"):
        t = db.query(Transaction).filter(Transaction.id == key[2:],
                                         Transaction.user_id == user_id).first()
        return shown(db, key[2:], t.item_id if t else None)
    return True


def approved_es(plan: MonthlyPlan, db: Session = None) -> int:
    db = db or object_session(plan)
    hk = hidden_keys(db, plan)
    return start_es(plan, db) + sum(c.amt for c in plan.changes if c.key not in hk)


def targets(db: Session, user_id: str, mk: str) -> Dict[str, int]:
    plan = get_plan(db, user_id, mk)
    if not plan:
        return {}
    items = {it.id: it for it in plan.items}
    hid_items = hidden_item_ids(db, user_id)
    out: Dict[str, int] = {}
    if plan.M != saved_m(plan):
        out["m:plan"] = plan.M - saved_m(plan)
    for it in plan.items:
        if hid_item(db, it):   # HIS-43: as if the item was never set
            continue
        out[f"i:{it.id}"] = (it.plan_e or 0) - commit(db, user_id, mk, it)
    for t in month_txns(db, user_id, mk):
        if t.pre_plan or not counts(t, hid_items):
            continue
        if t.type in ("income", "expense"):
            # On a live item the entry acts through the item's i: key; otherwise it is
            # money added (income) or an unplanned expense on its own (decision 13 Dec 2026).
            item = items.get(t.item_id) if t.item_id else None
            if not item or item.removed:
                out[f"t:{t.id}"] = t.amt if t.type == "income" else -t.amt
    return out


def formula_es(db: Session, user_id: str, mk: str) -> int:
    plan = get_plan(db, user_id, mk)
    if not plan:
        return 0
    return start_es(plan) + sum(targets(db, user_id, mk).values())


# ── item statistics (HIS-12: integer paise only) ─────────────────────────────

# Month-end forecast for daily items (decisions 06 Dec 2026). Spending is front-loaded: the
# first FRONT_DAYS days of a month carry FRONT_SHARE of a daily item's spending, the rest of
# the month the remainder. The forecast compares the actual pace with this profile.
FRONT_DAYS = 18
FRONT_SHARE = Fraction(65, 100)
PACE_DAYS = 7   # the actual pace gets full weight after this many days (before: blended with plan)


def profile_share(t: int, D: int) -> Fraction:
    """Expected share of a daily item's monthly spending in the first t days of a D-day month."""
    t = max(0, min(t, D))
    if t <= FRONT_DAYS:
        return FRONT_SHARE * t / FRONT_DAYS
    return FRONT_SHARE + (1 - FRONT_SHARE) * (t - FRONT_DAYS) / (D - FRONT_DAYS)


def daily_forecast(E: int, D: int, n: int, X: int, Xn: int, O: int, current: bool) -> int:
    """F for an open daily item: everything spent so far (today included, so every entry moves it)
    + the planned spending after today, scaled by the pace so far (actual vs the profile)."""
    if E <= 0:
        return X
    if n == 0:
        pace = Fraction(1)
    else:
        expected = E * profile_share(n, D)
        actual = Fraction(Xn - O) / expected
        w = Fraction(min(n, PACE_DAYS), PACE_DAYS)
        pace = w * actual + (1 - w)
    after = 1 - profile_share(n + (1 if current else 0), D)
    return round_half_up(X + E * after * max(Fraction(0), pace))

def item_stats(db: Session, user_id: str, mk: str, item: PlanItem,
               today: Optional[str] = None) -> dict:
    td = today or today_str()
    D = days_in(mk)
    if mk < mk_of(td):
        n = D
    elif mk > mk_of(td):
        n = 0
    else:
        n = int(td[8:10]) - 1

    E = item.E
    txns = spent_txns(db, user_id, mk, item.id)
    X = sum(sgn(t) for t in txns)
    Xn = sum(sgn(t) for t in txns if mk < mk_of(td) or t.date < td)
    today_spent = sum(sgn(t) for t in txns if t.date == td)
    remaining = E - X

    limit = can = 0
    F = X

    if not item.done:
        if item.type == "daily":
            # today's limit = max(0, (E - X_before_today) / (D - n)), floored (conservative)
            limit = max(0, (E - Xn) // (D - n)) if D - n > 0 else 0
            can = max(0, limit - today_spent)
            O = sum(sgn(t) for t in txns if t.oneoff and t.date < td)
            F = daily_forecast(E, D, n, X, Xn, O, mk == mk_of(td))
        else:  # fixed | occasional
            F = max(E, X)
            can = max(0, remaining)

    # Status (BRD 4.6), integer cross-multiplication instead of float percentages.
    forecast_over = F > E
    if X > E:
        status = "Exceeded"
    elif item.done:
        status = "Completed"
    elif E > 0 and X * 100 >= 90 * E:
        status = "Critical"
    elif E > 0 and X * 100 >= 75 * E:
        status = "Watch"      # 75% or more
    elif forecast_over:
        status = "Overspend Risk"   # below 75% but forecast F above estimate E (kept separate, client decision)
    else:
        status = "Safe"

    return {
        "X": X,
        "remaining": remaining,
        "today_spent": today_spent,
        "limit": int(limit),
        "can": int(can),
        "F": int(F),
        "pct": (X / E) if E else 0.0,   # display ratio only, never used in money math
        "status": status,
        "forecast_over": forecast_over,
    }


# ── forecast ES ──────────────────────────────────────────────────────────────

def forecast_es(db: Session, user_id: str, mk: str, today: Optional[str] = None) -> int:
    plan = get_plan(db, user_id, mk)
    if not plan:
        return 0
    v = formula_es(db, user_id, mk)
    for it in plan.items:
        if it.removed or it.done or hid_item(db, it):
            continue
        s = item_stats(db, user_id, mk, it, today)
        # Decision 06 Dec 2026: both ways. An item heading below its estimate raises the
        # forecast saving, one heading above lowers it (spending above E is already counted).
        v += max(it.E, s["X"]) - s["F"]
    return int(v)


# ── pending changes list ──────────────────────────────────────────────────────

def pending_list(db: Session, user_id: str, mk: str, today: Optional[str] = None) -> List[dict]:
    if revealing(db):
        # Shown hidden data never asks for approval (decision 08 Dec 2026): the same list as
        # when it is hidden.
        with unrevealed(db):
            return pending_list(db, user_id, mk, today)
    plan = get_plan(db, user_id, mk)
    if not plan:
        return []
    td = today or today_str()
    tg = targets(db, user_id, mk)
    ap: Dict[str, int] = {}
    for c in plan.changes:
        ap[c.key] = ap.get(c.key, 0) + c.amt

    # HIS-43/46: nothing hidden makes or shows a pending change, and none is counted.
    keys = set(list(tg.keys()) + list(ap.keys())) - hidden_keys(db, plan)
    out = []
    for key in keys:
        amt = (tg.get(key, 0)) - (ap.get(key, 0))
        if not amt:
            continue
        item_id = key[2:]
        cause = label = ""
        hidden = False
        event_date = td

        if key[0] == "m":
            label = "Money in hand"
            cause = "Money in hand corrected"
        elif key[0] == "i":
            it = next((i for i in plan.items if i.id == item_id), None)
            label = it.name if it else "Item"
            if it:
                hidden = it.hidden
                x = spent(db, user_id, mk, item_id)
                lx = spent_txns(db, user_id, mk, item_id)
                if lx:
                    event_date = sorted(lx, key=lambda t: t.date)[-1].date
                if it.removed:
                    cause = "Unused item removed"
                elif it.done:
                    if not ap.get(key):
                        cause = ("Completed below estimate" if x < it.E else
                                 "Spending beyond estimate" if x > it.E else "Estimate changed")
                    elif amt < 0:
                        cause = "New spending on a completed item"
                    else:
                        cause = "Reversal: entry corrected"
                elif x > it.E:
                    cause = "Reversal: entry corrected" if ap.get(key) and amt > 0 else "Spending beyond estimate"
                elif it.plan_e is None and not ap.get(key):
                    cause = "Item added mid-month"
                elif ap.get(key):
                    cause = "Reversal: item reopened or entry corrected"
                else:
                    cause = "Estimate changed"
                if it.done and x < it.E and it.done_date:
                    event_date = it.done_date
                if lx and amt > 0 and sorted(lx, key=lambda t: t.date)[-1].type == "income":
                    cause = "Money received for this item"
            else:
                cause = "Reversal: item deleted"
        else:
            t = db.query(Transaction).filter(Transaction.id == item_id,
                                             Transaction.user_id == user_id).first()
            if key not in tg:
                old_change = next((c for c in plan.changes if c.key == key), None)
                label = t.cat if t else (old_change.item_name if old_change else "Entry")
                cause = "Reversal: entry deleted or relinked"
                hidden = bool(old_change and old_change.hidden) or bool(t and is_hidden(t, db))
            else:
                if ap.get(key):
                    cause = "Entry corrected"
                elif t and t.type == "income":
                    cause = "Money added"
                else:
                    cause = "Unplanned expense"
                if t:
                    label = t.cat or ""
                    hidden = is_hidden(t, db)
                    event_date = t.date

        out.append({"key": key, "amt": amt, "cause": cause, "item": label,
                    "hidden": hidden, "date": event_date})
    out.sort(key=lambda x: (x["date"], x["key"]))   # 3rd break test: was set order (random)
    return out


# ── approve ───────────────────────────────────────────────────────────────────

def approve(db: Session, user_id: str, keys: List[str], mk: str,
            today: Optional[str] = None) -> None:
    td = today or today_str()
    plan = get_plan(db, user_id, mk)
    if not plan:
        return
    # Read the plan again (after the caller's lock): another request may have approved meanwhile.
    db.expire_all()
    _clear_cache(db)
    after = approved_es(plan)
    pending = {p["key"]: p for p in pending_list(db, user_id, mk, td)}
    done = {}
    for c in plan.changes:
        n, total = done.get(c.key, (0, 0))
        done[c.key] = (n + 1, total + c.amt)
    for key in dict.fromkeys(keys):   # a key sent twice counts once
        if key not in pending:
            continue
        c_data = pending[key]
        after += c_data["amt"]
        # Break testing 09 Dec 2026: the id comes from what was approved for this key so far,
        # so two approvals racing on the same state make the same id and only one is saved.
        n, total = done.get(key, (0, 0))
        change = PlanChange(
            id=hashlib.sha256(f"{plan.id}|{key}|{n}|{total}".encode()).hexdigest()[:32],
            user_id=user_id,
            plan_id=plan.id,
            key=key,
            amt=c_data["amt"],
            cause=c_data["cause"],
            item_name=c_data["item"],
            hidden=c_data["hidden"],
            date=c_data["date"],
            approved_at=td,
            after=after,
        )
        db.add(change)
    db.commit()
    if plan.closed_date:   # HIS-41: approving a closed month's change updates its record
        db.refresh(plan)
        plan.closed_end_es = approved_es(plan)
        db.commit()


# ── alerts ────────────────────────────────────────────────────────────────────

def run_checks(db: Session, user_id: str, mk: str, prev_es: Optional[int] = None,
               today: Optional[str] = None) -> List[dict]:
    from app.models.plan import Alert, ExceededRecord
    td = today or today_str()
    plan = get_plan(db, user_id, mk)
    if not plan:
        return []
    # HIS-41: a backdated entry into a closed month updates that month's record and its
    # exceeded records, but raises no alerts.
    closed = bool(plan.closed_date)
    fresh = []
    # Build set of already-alerted keys
    alerted: Dict[str, int] = {}
    for item in plan.items:
        if item.alerted:
            alerted.update(item.alerted)

    for it in plan.items:
        if it.removed or it.hidden:   # HIS-43: a hidden item raises no alert and no record
            continue
        s = item_stats(db, user_id, mk, it, td)
        for level in (() if closed else ("Overspend Risk", "Watch", "Critical", "Exceeded")):
            if s["status"] == level or (level == "Exceeded" and s["X"] > it.E):
                k = f"{it.id}:{level}"
                if k not in alerted:
                    # reassign (not mutate) so SQLAlchemy persists the JSON change
                    it.alerted = {**(it.alerted or {}), k: 1}
                    alerted[k] = 1
                    a = Alert(id=new_id(), user_id=user_id, plan_id=plan.id,
                              item_id=it.id, level=level, date=td, read=False)
                    db.add(a)
                    fresh.append({"item_id": it.id, "level": level, "date": td})
                    break

        # Exceeded record
        if s["X"] > it.E:
            existing = next((r for r in plan.exceeded if r.item_id == it.id), None)
            now_es = formula_es(db, user_id, mk)
            if not existing:
                er = ExceededRecord(
                    id=new_id(), user_id=user_id, plan_id=plan.id,
                    item_id=it.id, name=it.name, date=td,
                    over=s["X"] - it.E,
                    before=prev_es if prev_es is not None else now_es + (s["X"] - it.E),
                    after=now_es, hidden=it.hidden,
                )
                db.add(er)
            elif s["X"] - it.E > existing.over:
                existing.over = s["X"] - it.E
                existing.after = now_es

    if closed:
        refresh_closed(db, plan)
    db.commit()
    return fresh


def refresh_closed(db: Session, plan: MonthlyPlan) -> None:
    """A closed month's record follows later changes (backdated entry, hide, unhide)."""
    if not plan.closed_date:
        return
    counted = [it for it in plan.items if not it.removed and not it.hidden]
    plan.closed_actual = sum(spent(db, plan.user_id, plan.month_key, it.id) for it in counted)
    plan.closed_estimates = sum(it.E for it in counted)
    plan.closed_start_es = start_es(plan)
    plan.closed_end_es = approved_es(plan, db)
