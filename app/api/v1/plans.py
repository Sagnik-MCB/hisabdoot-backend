import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from app.core.database import get_db
from app.models.plan import MonthlyPlan, PlanItem
from app.schemas.plan import (MonthlyPlanCreate, MonthlyPlanOut, PlanItemCreate,
                               PlanItemUpdate, PlanItemOut, PlanChangeOut,
                               ExceededRecordOut, AlertOut, ApproveRequest)
from app.services.calc import (item_stats, forecast_es, formula_es, approved_es,
                                 start_es, pending_list, approve, run_checks,
                                 mk_of, today_str, days_in, spent, m_label)

router = APIRouter(prefix="/plans", tags=["plans"])


def _item_out(db: Session, mk: str, it: PlanItem) -> PlanItemOut:
    s = item_stats(db, mk, it)
    return PlanItemOut(
        id=it.id, name=it.name, E=it.E, plan_e=it.plan_e,
        type=it.type, due=it.due, done=it.done, done_date=it.done_date,
        hidden=it.hidden, removed=it.removed,
        spent=s["X"], today_spent=s["today_spent"], remaining=s["remaining"], limit=s["limit"],
        can=s["can"], forecast=s["F"], pct=s["pct"], status=s["status"],
    )


def _plan_out(plan: MonthlyPlan, db: Session) -> MonthlyPlanOut:
    mk = plan.month_key
    items = [_item_out(db, mk, it) for it in plan.items if not it.removed]
    return MonthlyPlanOut(
        id=plan.id, month_key=mk, M=plan.M, saved_at=plan.saved_at,
        closed_date=plan.closed_date,
        closed_start_es=plan.closed_start_es, closed_end_es=plan.closed_end_es,
        closed_estimates=plan.closed_estimates, closed_actual=plan.closed_actual,
        items=items,
        changes=[PlanChangeOut(id=c.id, key=c.key, amt=c.amt, cause=c.cause,
                               item_name=c.item_name or "", hidden=c.hidden,
                               date=c.date, approved_at=c.approved_at, after=c.after)
                 for c in plan.changes],
        alerts=[AlertOut(id=a.id, item_id=a.item_id, level=a.level,
                         date=a.date, read=a.read) for a in plan.alerts],
        exceeded=[ExceededRecordOut(id=e.id, item_id=e.item_id, name=e.name,
                                    date=e.date, over=e.over, before=e.before,
                                    after=e.after, hidden=e.hidden, month_key=mk)
                  for e in plan.exceeded],
        approved_es=approved_es(plan, db),
        formula_es=formula_es(db, mk),
        forecast_es=forecast_es(db, mk),
        pending_count=len(pending_list(db, mk)),
    )


@router.get("", response_model=List[MonthlyPlanOut])
def list_plans(db: Session = Depends(get_db)):
    return [_plan_out(p, db) for p in
            db.query(MonthlyPlan).order_by(MonthlyPlan.month_key.desc()).all()]


@router.get("/{mk}", response_model=MonthlyPlanOut)
def get_plan(mk: str, db: Session = Depends(get_db)):
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        raise HTTPException(404, detail=f"No plan for {mk}")
    return _plan_out(plan, db)


@router.post("", response_model=MonthlyPlanOut, status_code=201)
def create_plan(body: MonthlyPlanCreate, db: Session = Depends(get_db)):
    existing = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == body.month_key).first()
    if existing:
        raise HTTPException(400, detail="Plan for this month already exists")
    plan = MonthlyPlan(
        id=str(uuid.uuid4())[:8],
        month_key=body.month_key,
        M=body.M,
        saved_at=today_str(),
    )
    db.add(plan); db.flush()
    for i, it in enumerate(body.items):
        item = PlanItem(
            id=str(uuid.uuid4())[:8], plan_id=plan.id,
            name=it.name, E=it.E, plan_e=it.E,
            type=it.type, due=it.due, hidden=it.hidden,
            sort_order=i,
        )
        db.add(item)
    # Mark existing transactions for this month as pre_plan
    from app.models.transaction import Transaction
    db.query(Transaction).filter(Transaction.date.startswith(body.month_key)).update(
        {"pre_plan": True, "item_id": None}
    )
    db.commit(); db.refresh(plan)
    return _plan_out(plan, db)


# ── items ─────────────────────────────────────────────────────────────────────

@router.post("/{mk}/items", response_model=PlanItemOut, status_code=201)
def add_item(mk: str, body: PlanItemCreate, db: Session = Depends(get_db)):
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        raise HTTPException(404)
    item = PlanItem(
        id=str(uuid.uuid4())[:8], plan_id=plan.id,
        name=body.name, E=body.E, plan_e=None,  # added mid-month
        type=body.type, due=body.due, hidden=body.hidden,
        sort_order=len(plan.items),
    )
    db.add(item); db.commit(); db.refresh(item)
    run_checks(db, mk)
    return _item_out(db, mk, item)


@router.put("/{mk}/items/{item_id}", response_model=PlanItemOut)
def update_item(mk: str, item_id: str, body: PlanItemUpdate, db: Session = Depends(get_db)):
    item = db.query(PlanItem).filter(PlanItem.id == item_id).first()
    if not item:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(item, k, v)
    db.commit(); db.refresh(item)
    run_checks(db, mk)
    return _item_out(db, mk, item)


@router.post("/{mk}/items/{item_id}/toggle-done")
def toggle_done(mk: str, item_id: str, db: Session = Depends(get_db)):
    item = db.query(PlanItem).filter(PlanItem.id == item_id).first()
    if not item:
        raise HTTPException(404)
    item.done = not item.done
    item.done_date = today_str() if item.done else None
    db.commit()
    run_checks(db, mk)
    pending = pending_list(db, mk)
    return {"done": item.done, "pending": pending}


@router.delete("/{mk}/items/{item_id}", status_code=204)
def remove_item(mk: str, item_id: str, db: Session = Depends(get_db)):
    item = db.query(PlanItem).filter(PlanItem.id == item_id).first()
    if not item:
        raise HTTPException(404)
    if spent(db, mk, item_id) > 0:
        raise HTTPException(400, detail="Cannot remove item with spending")
    item.removed = True
    db.commit()
    run_checks(db, mk)


# ── approvals ─────────────────────────────────────────────────────────────────

@router.get("/{mk}/pending")
def get_pending(mk: str, db: Session = Depends(get_db)):
    return pending_list(db, mk)


@router.post("/{mk}/approve")
def approve_changes(mk: str, body: ApproveRequest, db: Session = Depends(get_db)):
    approve(db, body.keys, mk)
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    return {"approved_es": approved_es(plan, db) if plan else 0}


# ── close month ───────────────────────────────────────────────────────────────

@router.post("/{mk}/close")
def close_month(mk: str, db: Session = Depends(get_db)):
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        raise HTTPException(404)
    if plan.closed_date:
        raise HTTPException(400, detail="Month already closed")
    td = today_str()
    # Mark all open items as done
    for it in plan.items:
        if not it.removed and not it.done:
            it.done = True
            it.done_date = td
    db.commit()
    # Approve all pending
    pending = pending_list(db, mk)
    approve(db, [p["key"] for p in pending], mk)
    # Reload plan
    db.refresh(plan)
    plan.closed_date = td
    plan.closed_start_es = start_es(plan, db)
    plan.closed_end_es = approved_es(plan, db)
    plan.closed_estimates = sum(it.E for it in plan.items if not it.removed)
    plan.closed_actual = sum(spent(db, mk, it.id) for it in plan.items)
    db.commit()
    return _plan_out(plan, db)


@router.patch("/{mk}", response_model=MonthlyPlanOut)
def update_plan(mk: str, body: dict, db: Session = Depends(get_db)):
    plan = db.query(MonthlyPlan).filter(MonthlyPlan.month_key == mk).first()
    if not plan:
        raise HTTPException(404)
    if plan.closed_date:
        raise HTTPException(400, detail="Month already closed")
    if "M" in body:
        if type(body["M"]) is not int or body["M"] < 0:
            raise HTTPException(422, detail="Invalid income")
        plan.M = body["M"]
    db.commit()
    run_checks(db, mk)
    return _plan_out(plan, db)
