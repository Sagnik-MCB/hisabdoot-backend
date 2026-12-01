import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app.core.database import get_db
from app.models.recurring import RecurringEntry
from app.schemas.recurring import RecurringCreate, RecurringUpdate, RecurringOut
from app.services.calc import today_str, add_days, add_month, mk_of, days_in

router = APIRouter(prefix="/recurring", tags=["recurring"])

FREQ_STEP = {
    "daily": ("d", 1), "weekly": ("d", 7),
    "monthly": ("m", 1), "quarterly": ("m", 3),
    "halfyearly": ("m", 6), "yearly": ("m", 12),
}


def next_due(r: RecurringEntry) -> str:
    unit, step = FREQ_STEP.get(r.freq, ("m", 1))
    k = 0
    d = r.start
    while d <= (r.last or "") or d < today_str():
        k += 1
        if unit == "d":
            d = add_days(r.start, k * step)
        else:
            mk = add_month(mk_of(r.start), k * step)
            day = min(int(r.start[8:10]), days_in(mk))
            d = f"{mk}-{day:02d}"
    return d


@router.get("", response_model=List[RecurringOut])
def list_recurring(db: Session = Depends(get_db)):
    recs = db.query(RecurringEntry).all()
    return [RecurringOut(**{c.name: getattr(r, c.name) for c in RecurringEntry.__table__.columns},
                         next_due=next_due(r)) for r in recs]


@router.post("", response_model=RecurringOut, status_code=201)
def create_recurring(body: RecurringCreate, db: Session = Depends(get_db)):
    r = RecurringEntry(
        id=body.id or str(uuid.uuid4())[:8],
        type=body.type, name=body.name, amt=body.amt, freq=body.freq,
        start=body.start, last=body.last or "",
        cat=body.cat, acc=body.acc, item_name=body.item_name,
        hidden=body.hidden, active=body.active,
    )
    db.add(r); db.commit(); db.refresh(r)
    return RecurringOut(**{c.name: getattr(r, c.name) for c in RecurringEntry.__table__.columns},
                        next_due=next_due(r))


@router.put("/{rec_id}", response_model=RecurringOut)
def update_recurring(rec_id: str, body: RecurringUpdate, db: Session = Depends(get_db)):
    r = db.query(RecurringEntry).filter(RecurringEntry.id == rec_id).first()
    if not r:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(r, k, v)
    db.commit(); db.refresh(r)
    return RecurringOut(**{c.name: getattr(r, c.name) for c in RecurringEntry.__table__.columns},
                        next_due=next_due(r))


@router.delete("/{rec_id}", status_code=204)
def delete_recurring(rec_id: str, db: Session = Depends(get_db)):
    r = db.query(RecurringEntry).filter(RecurringEntry.id == rec_id).first()
    if not r:
        raise HTTPException(404)
    db.delete(r); db.commit()


@router.post("/post-due")
def post_due_entries(db: Session = Depends(get_db)):
    """Post all due recurring entries up to today."""
    import uuid as _uuid
    from app.models.transaction import Transaction
    from app.models.plan import MonthlyPlan, PlanItem
    from app.services.calc import run_checks, formula_es

    td = today_str()
    posted = []
    for r in db.query(RecurringEntry).filter(RecurringEntry.active == True).all():  # noqa
        unit, step = FREQ_STEP.get(r.freq, ("m", 1))
        k = 0
        while True:
            if unit == "d":
                d = add_days(r.start, k * step)
            else:
                mk = add_month(mk_of(r.start), k * step)
                day = min(int(r.start[8:10]), days_in(mk))
                d = f"{mk}-{day:02d}"
            if d > td:
                break
            if d <= (r.last or ""):
                k += 1; continue
            # Find matching plan item
            item_id = None
            if r.type == "expense" and r.item_name:
                plan = db.query(MonthlyPlan).filter(
                    MonthlyPlan.month_key == mk_of(d)).first()
                if plan:
                    it = next((i for i in plan.items
                               if not i.removed and i.name == r.item_name), None)
                    if it:
                        item_id = it.id
            t = Transaction(
                id=str(_uuid.uuid4())[:8],
                type=r.type, amt=r.amt, date=d, time="09:00",
                cat=r.cat, sub="", acc=r.acc,
                item_id=item_id, note=r.name, tags=["recurring"],
                hidden=r.hidden, rec_id=r.id,
            )
            db.add(t)
            r.last = d
            posted.append(r.name)
            k += 1
    db.commit()
    for mk in {mk_of(td)}:
        run_checks(db, mk)
    return {"posted": posted}
