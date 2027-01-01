from typing import List

import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_strong_unlock, ensure_unlocked, get_current_user, unlock_method, unlock_state
from app.core.errors import ApiError
from app.core.scope import q
from app.core.security import new_id
from app.models.plan import MonthlyPlan, PlanItem
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.plan import (MAX_BALANCE, MONTH_RE, AlertOut, AlertReadRequest, ApproveRequest, ExceededRecordOut, MonthlyPlanCreate,
                              MonthlyPlanOut, PlanChangeOut, PlanItemCreate, PlanItemOut,
                              PlanItemUpdate)
from app.services.calc import (approve, lock_plan, approved_es, forecast_es, formula_es, get_plan,
                               hidden_keys, item_stats, mk_of, pending_list, money_in_hand, hidden_start_delta,
                               item_has_entries, pending_picked, refresh_closed, run_checks,
                               shown, spent, start_es, today_str, unrevealed)


def _valid_month(request: Request) -> None:
    """Break testing 09 Dec 2026: a month like 2026-13 or 0000-01 in the path made a 500."""
    mk = request.path_params.get("mk")
    if mk is not None and not re.fullmatch(MONTH_RE, mk):
        raise ApiError(422, "invalid_month")


router = APIRouter(prefix="/plans", tags=["plans"], dependencies=[Depends(_valid_month)])

HIDDEN_PLACEHOLDER = "Hidden item"


def _today_left(it: PlanItem, s: dict) -> int:
    """Signed counterpart of `can` (may be negative)."""
    if it.done:
        return 0
    if it.type == "daily":
        return s["limit"] - s["today_spent"]
    return s["remaining"]


def _item_out(db: Session, user_id: str, mk: str, it: PlanItem) -> PlanItemOut:
    s = item_stats(db, user_id, mk, it)
    return PlanItemOut(
        id=it.id, name=it.name, E=it.E, plan_e=it.plan_e,
        type=it.type, due=it.due, done=bool(it.done), done_date=it.done_date,
        hidden=bool(it.hidden), removed=bool(it.removed),
        enc_name=it.enc_name, enc_note=it.enc_note,
        spent=s["X"], today_spent=s["today_spent"], remaining=s["remaining"], limit=s["limit"],
        can=s["can"], today_left=_today_left(it, s),
        forecast=s["F"], pct=s["pct"], status=s["status"], forecast_over=s["forecast_over"],
    )


def _plan_out(plan: MonthlyPlan, db: Session, user_id: str, show_hidden: bool) -> MonthlyPlanOut:
    """Hidden items/changes/alerts/records are omitted unless unlocked (HD-04). No ES figure
    and no count includes anything hidden (HIS-43/46, decision 06 Dec 2026)."""
    mk = plan.month_key
    # 13 Dec 2026: with hidden data shown, only the hidden things the user picked appear.
    vis = lambda hidden, picked=True: not hidden or (show_hidden and picked)  # noqa: E731
    hidden_ids = {it.id for it in plan.items if it.hidden}
    hk = hidden_keys(db, plan)
    with unrevealed(db):
        raw_hk = hidden_keys(db, plan)
    pick_i = lambda item_id: shown(db, item_id=item_id)  # noqa: E731
    items = {it.id: it for it in plan.items}
    pending = pending_list(db, user_id, mk)
    pend_amt = {p["key"]: p["amt"] for p in pending}

    def now_over(item_id: str) -> int:
        it = items.get(item_id)
        return max(0, spent(db, user_id, mk, item_id) - it.E) if it else 0
    return MonthlyPlanOut(
        # 1 Jan 2027: M is saved without hidden entries; the shown ones are added back here
        id=plan.id, month_key=mk, M=plan.M + (d := hidden_start_delta(db, user_id, mk)),
        M0=None if plan.M0 is None else plan.M0 + d, saved_at=plan.saved_at,
        closed_date=plan.closed_date,
        closed_start_es=plan.closed_start_es, closed_end_es=plan.closed_end_es,
        closed_estimates=plan.closed_estimates, closed_actual=plan.closed_actual,
        items=[_item_out(db, user_id, mk, it) for it in plan.items
               if not it.removed and vis(it.hidden, pick_i(it.id))],
        changes=[PlanChangeOut(id=c.id, key=c.key, amt=c.amt, cause=c.cause,
                               item_name=c.item_name or "", hidden=bool(c.hidden),
                               date=c.date, approved_at=c.approved_at, after=c.after)
                 for c in plan.changes if vis(c.key in raw_hk, c.key not in hk)],
        alerts=[AlertOut(id=a.id, item_id=a.item_id, level=a.level, date=a.date, read=bool(a.read),
                         item_name=items[a.item_id].name if a.item_id in items else "",
                         amt=pend_amt.get(f"i:{a.item_id}", 0) if a.level == "Exceeded" else 0)
                for a in plan.alerts if vis(a.item_id in hidden_ids, pick_i(a.item_id))],
        exceeded=[ExceededRecordOut(id=e.id, item_id=e.item_id, name=e.name, date=e.date,
                                    over=e.over, before=e.before, after=e.after,
                                    hidden=bool(e.hidden), month_key=mk,
                                    now_over=(n := now_over(e.item_id)), corrected=n < e.over)
                  for e in plan.exceeded if vis(e.hidden or e.item_id in hidden_ids, pick_i(e.item_id))],
        start_es=start_es(plan),
        approved_es=approved_es(plan, db),
        formula_es=formula_es(db, user_id, mk),
        forecast_es=forecast_es(db, user_id, mk),
        pending_count=len(pending),
        pending_delta=sum(p["amt"] for p in pending),
        **_pending_days(db, user_id, mk),
        pending=[p for p in pending if vis(p["hidden"], pending_picked(db, user_id, p["key"]))],
    )


def _pending_days(db: Session, user_id: str, mk: str) -> dict:
    """HIS-87: Pending days (HIS-54/57) in this month and overall."""
    from app.models.settings import AppSettings
    days = (db.query(AppSettings.days).filter(AppSettings.user_id == user_id).scalar()) or {}
    td = today_str()
    pend = [d for d, v in days.items() if v == "pending" and d <= td]
    return {"pending_days": sum(1 for d in pend if d.startswith(mk)), "pending_days_total": len(pend)}


def _owned_plan(db: Session, user: User, mk: str) -> MonthlyPlan:
    plan = get_plan(db, user.id, mk)
    if not plan:
        raise ApiError(404, f"No plan for {mk}")
    return plan


def _owned_item(db: Session, user: User, plan: MonthlyPlan, item_id: str, unlocked: bool) -> PlanItem:
    item = q(db, PlanItem, user).filter(PlanItem.id == item_id, PlanItem.plan_id == plan.id).first()
    if not item:
        raise ApiError(404, "not_found")
    if item.hidden:
        ensure_unlocked(unlocked)
    return item


@router.get("", response_model=List[MonthlyPlanOut])
def list_plans(inc_hidden: bool = False, db: Session = Depends(get_db),
               user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if inc_hidden:
        ensure_unlocked(unlocked)
    return [_plan_out(p, db, user.id, inc_hidden) for p in
            q(db, MonthlyPlan, user).order_by(MonthlyPlan.month_key.desc()).all()]


@router.get("/{mk}", response_model=MonthlyPlanOut)
def get_plan_route(mk: str, inc_hidden: bool = False, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if inc_hidden:
        ensure_unlocked(unlocked)
    return _plan_out(_owned_plan(db, user, mk), db, user.id, inc_hidden)


def _item_name(body) -> str:
    name = (body.name or "").strip()
    if body.hidden and body.enc_name:
        return HIDDEN_PLACEHOLDER   # HIS-18: never keep a plaintext copy of an encrypted name
    if not name:
        raise ApiError(422, "name_required")
    return name


def _check_money(db: Session, user: User, mk: str, M: int, unlocked: bool) -> None:
    """Decision 05 Dec 2026: money in hand must equal the accounts' total when the month starts.
    31 Dec 2026: the same figure the screen shows (money_in_hand), shown hidden entries too."""
    balance = money_in_hand(db, user.id, mk, unlocked)
    if M != balance:
        raise ApiError(422, "money_mismatch", balance=balance)


@router.get("/{mk}/money-in-hand")
def money_in_hand_route(mk: str, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                        unlocked: bool = Depends(unlock_state)):
    """Total of all accounts up to the day before the month starts: the M a new plan must use."""
    return {"month_key": mk, "balance": money_in_hand(db, user.id, mk, unlocked)}


@router.post("", response_model=MonthlyPlanOut, status_code=201)
def create_plan(body: MonthlyPlanCreate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if body.month_key > mk_of(today_str()):
        raise ApiError(422, "future_month")
    if get_plan(db, user.id, body.month_key):
        raise ApiError(409, "plan_exists")
    _check_money(db, user, body.month_key, body.M, unlocked)
    # 1 Jan 2027: saved without the shown hidden entries, so M matches the accounts both ways
    M = body.M - hidden_start_delta(db, user.id, body.month_key, unlocked)
    plan = MonthlyPlan(id=new_id(), user_id=user.id, month_key=body.month_key, M=M, M0=M,
                       saved_at=today_str())
    db.add(plan); db.flush()
    for i, it in enumerate(body.items):
        db.add(PlanItem(id=new_id(), user_id=user.id, plan_id=plan.id, name=_item_name(it),
                        E=it.E, plan_e=it.E, type=it.type, due=it.due, hidden=it.hidden,
                        enc_name=it.enc_name, enc_note=it.enc_note, sort_order=i,
                        done=False, removed=False, alerted={}))
    # Entries of this month recorded before the plan existed (this user's only)
    q(db, Transaction, user).filter(Transaction.date.startswith(body.month_key)).update(
        {"pre_plan": True, "item_id": None}, synchronize_session=False)
    try:
        db.commit()
    except IntegrityError:   # two saves at once: the other one made the plan
        db.rollback()
        raise ApiError(409, "plan_exists")
    db.refresh(plan)
    return _plan_out(plan, db, user.id, False)


# ── items ─────────────────────────────────────────────────────────────────────

@router.post("/{mk}/items", response_model=PlanItemOut, status_code=201)
def add_item(mk: str, body: PlanItemCreate, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    plan = _owned_plan(db, user, mk)
    item = PlanItem(id=new_id(), user_id=user.id, plan_id=plan.id, name=_item_name(body),
                    E=body.E, plan_e=None,  # added mid-month
                    type=body.type, due=body.due, hidden=body.hidden,
                    enc_name=body.enc_name, enc_note=body.enc_note,
                    sort_order=len(plan.items), done=False, removed=False, alerted={})
    db.add(item); db.commit(); db.refresh(item)
    run_checks(db, user.id, mk)
    return _item_out(db, user.id, mk, item)


@router.put("/{mk}/items/{item_id}", response_model=PlanItemOut)
@router.patch("/{mk}/items/{item_id}", response_model=PlanItemOut)
def update_item(mk: str, item_id: str, body: PlanItemUpdate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state),
                method: str | None = Depends(unlock_method)):
    plan = _owned_plan(db, user, mk)
    item = _owned_item(db, user, plan, item_id, unlocked)
    data = body.model_dump(exclude_unset=True)
    if item.hidden and data.get("hidden") is False:
        ensure_strong_unlock(method)   # HIS-48: unhiding needs the password or biometric
    data = {k: v for k, v in data.items() if v is not None or k.startswith("enc_")}
    if "E" in data and data["E"] <= 0:
        raise ApiError(422, "invalid_estimate")
    new_type = data.get("type", item.type)
    if new_type == "fixed":
        if data.get("due", item.due) is None:
            raise ApiError(422, "due_required")
    else:
        data["due"] = None
    if "name" in data and not (data["name"] or "").strip():
        if item.hidden or data.get("hidden"):
            data["name"] = HIDDEN_PLACEHOLDER
        else:
            data.pop("name")
    if data.get("enc_name"):
        data["name"] = HIDDEN_PLACEHOLDER   # HIS-18: hiding wipes the plaintext name
    for k, v in data.items():
        setattr(item, k, v)
    if "done" in data:
        item.done_date = today_str() if item.done else None
    db.commit(); db.refresh(item)
    run_checks(db, user.id, mk)
    return _item_out(db, user.id, mk, item)


@router.post("/{mk}/items/{item_id}/toggle-done")
def toggle_done(mk: str, item_id: str, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    plan = _owned_plan(db, user, mk)
    item = _owned_item(db, user, plan, item_id, unlocked)
    item.done = not item.done
    item.done_date = today_str() if item.done else None
    db.commit()
    run_checks(db, user.id, mk)
    pending = [p for p in pending_list(db, user.id, mk) if unlocked or not p["hidden"]]
    return {"done": item.done, "pending": pending}


@router.delete("/{mk}/items/{item_id}", status_code=204)
def remove_item(mk: str, item_id: str, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    plan = _owned_plan(db, user, mk)
    item = _owned_item(db, user, plan, item_id, unlocked)
    if item_has_entries(db, user.id, mk, item_id):
        raise ApiError(400, "Cannot remove item with spending")
    item.removed = True
    db.commit()
    run_checks(db, user.id, mk)


# ── approvals ─────────────────────────────────────────────────────────────────

@router.get("/{mk}/pending")
def get_pending(mk: str, inc_hidden: bool = False, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if inc_hidden:
        ensure_unlocked(unlocked)
    return [p for p in pending_list(db, user.id, mk)
            if not p["hidden"] or (inc_hidden and pending_picked(db, user.id, p["key"]))]


@router.post("/{mk}/approve")
def approve_changes(mk: str, body: ApproveRequest, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    plan = _owned_plan(db, user, mk)
    # Break testing 09 Dec 2026: one change sent twice (or two taps at once) was approved twice.
    # Approvals of a month run one at a time (row lock on Postgres), and each key counts once.
    lock_plan(db, plan)
    pending = {p["key"]: p for p in pending_list(db, user.id, mk)}
    if {k for k, p in pending.items() if p["hidden"]} & set(body.keys):
        ensure_unlocked(unlocked)
    keys, skipped = list(dict.fromkeys(body.keys)), []
    if body.expected is not None:   # HIS-35: never approve an amount the user did not see
        skipped = [k for k in keys if k in pending and body.expected.get(k) != pending[k]["amt"]]
        keys = [k for k in keys if k not in skipped]
    if body.keys and skipped and not keys:
        raise ApiError(409, "pending_changed", skipped=skipped)
    try:
        approve(db, user.id, keys, mk)
    except IntegrityError:   # the same change was approved by another request just now
        db.rollback()
        raise ApiError(409, "pending_changed", skipped=keys)
    db.refresh(plan)
    return {"approved_es": approved_es(plan, db), "skipped": skipped}


@router.post("/{mk}/alerts/read")
def mark_alerts_read(mk: str, body: AlertReadRequest, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    """HIS-38: alerts shown to the user are marked read. Ids from other plans are ignored."""
    plan = _owned_plan(db, user, mk)
    hidden_ids = {it.id for it in plan.items if it.hidden}
    want = set(body.ids)
    n = 0
    for a in plan.alerts:
        if a.id in want and not a.read and (unlocked or a.item_id not in hidden_ids):
            a.read = True
            n += 1
    db.commit()
    return {"read": n}


# ── close month ───────────────────────────────────────────────────────────────

@router.post("/{mk}/close", response_model=MonthlyPlanOut)
def close_month(mk: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    plan = _owned_plan(db, user, mk)
    if plan.closed_date:
        raise ApiError(409, "month_closed")
    td = today_str()
    if mk >= mk_of(td):   # HIS-41 (decision 06 Dec 2026): only after the month has ended
        raise ApiError(409, "month_not_ended", month=mk)
    # Decision 05 Dec 2026: the app never completes items or approves changes on its own.
    open_items = [it for it in plan.items if not it.removed and not it.done and not it.hidden]
    if open_items:
        raise ApiError(409, "items_open", count=len(open_items))
    pending = pending_list(db, user.id, mk)
    if pending:   # HIS-46: hidden items make no pending change, so no hidden count is sent
        raise ApiError(409, "pending_changes", count=len(pending))
    db.refresh(plan)
    plan.closed_date = td
    refresh_closed(db, plan)
    db.commit()
    return _plan_out(plan, db, user.id, False)


@router.patch("/{mk}", response_model=MonthlyPlanOut)
def update_plan(mk: str, body: dict, db: Session = Depends(get_db),
                user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    plan = _owned_plan(db, user, mk)
    if plan.closed_date:
        raise ApiError(409, "month_closed")
    if "M" in body:
        if type(body["M"]) is not int or not -MAX_BALANCE <= body["M"] <= MAX_BALANCE:
            raise ApiError(422, "invalid_money")
        # Decision 07 Dec 2026: money in hand can be edited to any amount on the Plan screen;
        # only a new plan must match the accounts (decision 05 Dec 2026)
        if plan.M0 is None:
            plan.M0 = plan.M
        # the difference from M0 waits as a pending change (HIS-35). 1 Jan 2027: the typed
        # amount is as shown, so the shown hidden entries are taken out before saving.
        plan.M = body["M"] - hidden_start_delta(db, user.id, mk, unlocked)
    db.commit()
    run_checks(db, user.id, mk)
    return _plan_out(plan, db, user.id, False)
