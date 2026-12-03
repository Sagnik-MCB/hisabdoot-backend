"""
Calculation engine — mirrors the prototype's JavaScript engine exactly.
All amounts are in paise (integer). Dates are ISO strings "YYYY-MM-DD".
"""
from typing import List, Dict, Optional, Tuple
from datetime import date, timedelta
import calendar
import math

from sqlalchemy.orm import Session

from app.models.plan import MonthlyPlan, PlanItem, PlanChange
from app.models.transaction import Transaction


# ── date helpers ──────────────────────────────────────────────────────────────

def today_str() -> str:
    return date.today().isoformat()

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


# ── balance helper ────────────────────────────────────────────────────────────

def account_balance(db: Session, acc_id: str, upto: Optional[str] = None) -> int:
    from app.models.account import Account
    acc = db.query(Account).filter(Account.id == acc_id).first()
    if not acc:
        return 0
    b = acc.opening
    q = db.query(Transaction)
    if upto:
        q = q.filter(Transaction.date <= upto)
    for t in q.all():
        if t.type == "income" and t.acc == acc_id:
            b += t.amt
        elif t.type == "expense" and t.acc == acc_id:
            b -= t.amt
        elif t.type == "transfer":
            if t.acc == acc_id:
                b -= t.amt
            if t.to_acc == acc_id:
                b += t.amt
    return b


def total_balance(db: Session, upto: Optional[str] = None) -> int:
    from app.models.account import Account
    return sum(account_balance(db, a.id, upto) for a in db.query(Account).all())


# ── transaction queries ───────────────────────────────────────────────────────

def month_txns(db: Session, mk: str) -> List[Transaction]:
    return db.query(Transaction).filter(
        Transaction.date.startswith(mk)
    ).all()

def is_hidden(t: Transaction, db: Session) -> bool:
    if t.hidden:
        return True
    if t.type == "expense" and t.item_id:
        item = db.query(PlanItem).filter(PlanItem.id == t.item_id).first()
        return bool(item and item.hidden)
    return False

def spent_txns(db: Session, mk: str, item_id: str) -> List[Transaction]:
    return db.query(Transaction).filter(
        Transaction.type == "expense",
        Transaction.item_id == item_id,
        Transaction.date.startswith(mk),
        Transaction.pre_plan == False,  # noqa
    ).all()

def spent(db: Session, mk: str, item_id: str) -> int:
    return sum(t.amt for t in spent_txns(db, mk, item_id))


# ── committed / targets / ES formula ─────────────────────────────────────────

def commit(db: Session, mk: str, item: PlanItem) -> int:
    if item.removed:
        return 0
    x = spent(db, mk, item.id)
    return x if item.done else max(item.E, x)

def start_es(plan: MonthlyPlan, db: Session) -> int:
    return plan.M - sum(i.plan_e or 0 for i in plan.items if not i.removed)

def approved_es(plan: MonthlyPlan, db: Session) -> int:
    return start_es(plan, db) + sum(c.amt for c in plan.changes)

def targets(db: Session, mk: str) -> Dict[str, int]:
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        return {}
    out: Dict[str, int] = {}
    for it in plan.items:
        out[f"i:{it.id}"] = (it.plan_e or 0) - commit(db, mk, it)
    for t in month_txns(db, mk):
        if t.pre_plan:
            continue
        if t.type == "income":
            out[f"t:{t.id}"] = t.amt
        elif t.type == "expense":
            item = db.query(PlanItem).filter(PlanItem.id == t.item_id).first() if t.item_id else None
            if not item or item.removed:
                out[f"t:{t.id}"] = -t.amt
    return out

def formula_es(db: Session, mk: str) -> int:
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        return 0
    return start_es(plan, db) + sum(targets(db, mk).values())


# ── item statistics ───────────────────────────────────────────────────────────

def item_stats(db: Session, mk: str, item: PlanItem, today: Optional[str] = None) -> dict:
    td = today or today_str()
    D = days_in(mk)
    if mk < mk_of(td):
        n = D
    elif mk > mk_of(td):
        n = 0
    else:
        n = int(td[8:10]) - 1

    txns = spent_txns(db, mk, item.id)
    X = sum(t.amt for t in txns)
    Xn = sum(t.amt for t in txns if mk < mk_of(td) or t.date < td)
    today_spent = sum(t.amt for t in txns if t.date == td)
    remaining = item.E - X

    limit = can = 0
    F = X

    if not item.done:
        if item.type == "daily":
            limit = max(0, (item.E - Xn) / (D - n)) if D - n > 0 else 0
            can = max(0, limit - today_spent)
            O = sum(t.amt for t in txns if t.oneoff and t.date < td)
            w = min(1.0, n / 14)
            if n == 0:
                r = item.E / D
            else:
                r = w * (Xn - O) / n + (1 - w) * item.E / D
            F = max(X, Xn + r * (D - n))
        elif item.type == "fixed":
            F = max(item.E, X)
            can = max(0, remaining)
        else:
            F = max(item.E, X)
            can = max(0, remaining)

    pct = X / item.E if item.E else 0
    if X > item.E:
        status = "Exceeded"
    elif item.done:
        status = "Completed"
    elif pct >= 0.9:
        status = "Critical"
    elif pct >= 0.75:
        status = "Watch"
    elif round(F) > item.E:
        status = "Overspend Risk"
    else:
        status = "Safe"

    return {
        "X": X,
        "remaining": remaining,
        "today_spent": today_spent,
        "limit": int(limit),
        "can": int(can),
        "F": round(F),
        "pct": pct,
        "status": status,
    }


# ── forecast ES ──────────────────────────────────────────────────────────────

def forecast_es(db: Session, mk: str, today: Optional[str] = None) -> int:
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        return 0
    v = formula_es(db, mk)
    for it in plan.items:
        if it.removed or it.done:
            continue
        s = item_stats(db, mk, it, today)
        v -= max(0, s["F"] - max(it.E, s["X"]))
    return round(v)


# ── pending changes list ──────────────────────────────────────────────────────

def pending_list(db: Session, mk: str, today: Optional[str] = None) -> List[dict]:
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        return []
    td = today or today_str()
    tg = targets(db, mk)
    ap: Dict[str, int] = {}
    for c in plan.changes:
        ap[c.key] = ap.get(c.key, 0) + c.amt

    keys = set(list(tg.keys()) + list(ap.keys()))
    out = []
    for key in keys:
        amt = (tg.get(key, 0)) - (ap.get(key, 0))
        if not amt:
            continue
        item_id = key[2:]
        cause = label = ""
        hidden = False
        event_date = td

        if key[0] == "i":
            it = next((i for i in plan.items if i.id == item_id), None)
            label = it.name if it else "Item"
            if it:
                hidden = it.hidden
                x = spent(db, mk, item_id)
                lx = spent_txns(db, mk, item_id)
                if lx:
                    event_date = sorted(lx, key=lambda t: t.date)[-1].date
                if it.removed:
                    cause = "Unused item removed"
                elif it.done and x < it.E:
                    cause = "Completed below estimate"
                elif it.done and ap.get(key) and amt < 0 and x <= it.E:
                    cause = "New spending on a completed item"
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
            else:
                cause = "Reversal: item deleted"
        else:
            t = db.query(Transaction).filter(Transaction.id == item_id).first()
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
    return out


# ── approve ───────────────────────────────────────────────────────────────────

def approve(db: Session, keys: List[str], mk: str, today: Optional[str] = None) -> None:
    import uuid
    td = today or today_str()
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        return
    after = approved_es(plan, db)
    pending = {p["key"]: p for p in pending_list(db, mk, td)}
    for key in keys:
        if key not in pending:
            continue
        c_data = pending[key]
        after += c_data["amt"]
        change = PlanChange(
            id=str(uuid.uuid4())[:8],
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


# ── alerts ────────────────────────────────────────────────────────────────────

def run_checks(db: Session, mk: str, prev_es: Optional[int] = None,
               today: Optional[str] = None) -> List[dict]:
    import uuid
    td = today or today_str()
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan or plan.closed_date:
        return []
    fresh = []
    # Build set of already-alerted keys
    alerted: Dict[str, int] = {}
    for item in plan.items:
        if item.alerted:
            alerted.update(item.alerted)

    for it in plan.items:
        if it.removed:
            continue
        s = item_stats(db, mk, it, td)
        for level in ("Overspend Risk", "Watch", "Critical", "Exceeded"):
            if s["status"] == level or (level == "Exceeded" and s["X"] > it.E):
                k = f"{it.id}:{level}"
                if k not in alerted:
                    if it.alerted is None:
                        it.alerted = {}
                    it.alerted[k] = 1
                    from app.models.plan import Alert
                    a = Alert(id=str(uuid.uuid4())[:8], plan_id=plan.id,
                              item_id=it.id, level=level, date=td, read=False)
                    db.add(a)
                    fresh.append({"item_id": it.id, "level": level, "date": td})
                    break

        # Exceeded record
        if s["X"] > it.E:
            existing = next((r for r in plan.exceeded if r.item_id == it.id), None)
            now_es = formula_es(db, mk)
            if not existing:
                from app.models.plan import ExceededRecord
                er = ExceededRecord(
                    id=str(uuid.uuid4())[:8], plan_id=plan.id,
                    item_id=it.id, name=it.name, date=td,
                    over=s["X"] - it.E,
                    before=prev_es if prev_es is not None else now_es + (s["X"] - it.E),
                    after=now_es, hidden=it.hidden,
                )
                db.add(er)
            elif s["X"] - it.E > existing.over:
                existing.over = s["X"] - it.E
                existing.after = now_es

    db.commit()
    return fresh
