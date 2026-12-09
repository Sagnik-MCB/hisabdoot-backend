from typing import List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_strong_unlock, ensure_unlocked, get_current_user, unlock_state, unlock_method
from app.core.errors import ApiError
from app.core.scope import check_refs, get_owned, q
from app.core.security import new_id
from app.models.recurring import RecurringEntry
from app.models.user import User
from app.schemas.recurring import RecurringCreate, RecurringOut, RecurringUpdate
from app.services.calc import add_days, add_month, days_in, get_plan, mk_of, run_checks, today_str

router = APIRouter(prefix="/recurring", tags=["recurring"])

FREQ_STEP = {
    "daily": ("d", 1), "weekly": ("d", 7),
    "monthly": ("m", 1), "quarterly": ("m", 3),
    "halfyearly": ("m", 6), "yearly": ("m", 12),
}


def _usable(r: RecurringEntry) -> bool:
    """A row saved before the input rules (break testing 09 Dec 2026) may be unusable: skip it."""
    try:
        return (r.type in ("income", "expense") and isinstance(r.amt, int) and 0 < r.amt
                and len(r.start or "") == 10 and "2000-01-01" <= add_days(r.start, 0) <= "2100-12-31"
                and (not r.last or (len(r.last) == 10 and r.last <= "2100-12-31")))
    except (TypeError, ValueError):
        return False


def next_due(r: RecurringEntry) -> Optional[str]:
    if not _usable(r):
        return None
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


def _out(r: RecurringEntry) -> RecurringOut:
    return RecurringOut(**{c.name: getattr(r, c.name) for c in RecurringEntry.__table__.columns
                           if c.name in RecurringOut.model_fields},
                        next_due=next_due(r))


def _kind_matches(db: Session, cat_id: Optional[str], typ: Optional[str]) -> None:
    from app.models.category import Category
    c = db.get(Category, cat_id) if cat_id else None
    if c is not None and typ and c.kind != typ:
        raise ApiError(422, "cat_kind_mismatch")


@router.get("", response_model=List[RecurringOut])
def list_recurring(inc_hidden: bool = False, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if inc_hidden:
        ensure_unlocked(unlocked)
    qq = q(db, RecurringEntry, user)
    if not inc_hidden:
        qq = qq.filter(RecurringEntry.hidden == False)  # noqa: E712
    return [_out(r) for r in qq.all()]


@router.post("", response_model=RecurringOut, status_code=201)
def create_recurring(body: RecurringCreate, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    check_refs(db, user, cat=body.cat, acc=body.acc)
    _kind_matches(db, body.cat, body.type)
    r = RecurringEntry(
        id=new_id(), user_id=user.id,
        type=body.type, name=body.name, amt=body.amt, freq=body.freq,
        start=body.start, last=body.last or "",
        cat=body.cat, acc=body.acc, item_name=body.item_name,
        hidden=body.hidden, active=body.active,
    )
    db.add(r); db.commit(); db.refresh(r)
    return _out(r)


def _owned(db, user, rec_id, unlocked) -> RecurringEntry:
    r = get_owned(db, RecurringEntry, rec_id, user)
    if r.hidden:
        ensure_unlocked(unlocked)
    return r


@router.put("/{rec_id}", response_model=RecurringOut)
def update_recurring(rec_id: str, body: RecurringUpdate, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state),
                     method: Optional[str] = Depends(unlock_method)):
    r = _owned(db, user, rec_id, unlocked)
    data = body.model_dump(exclude_none=True)
    if r.hidden and data.get("hidden") is False:
        ensure_strong_unlock(method)   # HIS-48
    check_refs(db, user, cat=data.get("cat"), acc=data.get("acc"))
    _kind_matches(db, data.get("cat", r.cat), data.get("type", r.type))
    for k, v in data.items():
        setattr(r, k, v)
    db.commit(); db.refresh(r)
    return _out(r)


@router.delete("/{rec_id}", status_code=204)
def delete_recurring(rec_id: str, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    r = _owned(db, user, rec_id, unlocked)
    db.delete(r); db.commit()


@router.post("/post-due")
def post_due_entries(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Post all of this user's due recurring entries up to today."""
    from app.models.transaction import Transaction

    td = today_str()
    posted = []
    months = {mk_of(td)}

    def post(r: RecurringEntry, d: str, plan) -> None:
        item_id = None
        if r.type == "expense" and r.item_name:
            it = next((i for i in plan.items if not i.removed and i.name == r.item_name), None)
            if it:
                item_id = it.id
        db.add(Transaction(
            id=new_id(), user_id=user.id,
            type=r.type, amt=r.amt, date=d, time="09:00",
            cat=r.cat, sub=None, acc=r.acc,
            item_id=item_id, note=r.name, tags=["recurring"],
            hidden=r.hidden, rec_id=r.id,
            oneoff=False, pre_plan=False,
        ))
        posted.append(r.name)
        months.add(mk_of(d))

    for r in q(db, RecurringEntry, user).filter(RecurringEntry.active == True).all():  # noqa: E712
        if not _usable(r):
            continue
        # 2nd break test 09 Dec 2026: a past month that never got a plan stopped every later
        # entry. Its date now waits in `skipped` and is posted once that month's plan is saved,
        # while later months go on as usual.
        waiting = []
        for d in [x for x in (r.skipped or "").split(",") if x]:
            plan = get_plan(db, user.id, mk_of(d))
            if plan:
                post(r, d, plan)
            else:
                waiting.append(d)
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
                k += 1
                continue
            plan = get_plan(db, user.id, mk_of(d))
            if plan:
                post(r, d, plan)
            elif mk_of(d) < mk_of(td):
                waiting.append(d)
            else:
                break   # this month: posted once its plan is saved
            r.last = d
            k += 1
        r.skipped = ",".join(sorted(set(waiting))[-400:])
    db.commit()
    for mk in sorted(months):
        run_checks(db, user.id, mk)
    return {"posted": posted}
