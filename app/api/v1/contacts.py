import re
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.core.scope import get_owned, lock_user, q, too_many
from app.core.security import new_id
from app.models.contact import Contact, ShareHistory
from app.models.user import User
from app.schemas.contact import ContactCreate, ContactOut, ContactUpdate, ShareIn
from app.services.calc import today_str
from app.services.phone import normalize_phone, same_number

router = APIRouter(prefix="/contacts", tags=["contacts"])

MAX_CONTACTS = 2000   # 3rd break test 10 Dec 2026


def _phone(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValueError:
        raise ApiError(422, "invalid_phone")


def _find_by_phone(db: Session, user: User, phone: str, skip: Optional[str] = None) -> Optional[Contact]:
    return next((c for c in q(db, Contact, user).all() if c.id != skip and same_number(c.phone, phone)), None)


def _out(c: Contact) -> ContactOut:
    out = ContactOut.model_validate(c)
    # newest first; created_at orders shares made on the same day
    out.history.sort(key=lambda h: (h.date, h.created_at or ""), reverse=True)
    return out


@router.get("", response_model=List[ContactOut])
def list_contacts(search: Optional[str] = Query(None, max_length=80), db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    rows = q(db, Contact, user).order_by(Contact.name).all()
    s = (search or "").strip().lower()
    if s:
        digits = re.sub(r"\D", "", s)
        rows = [c for c in rows if s in c.name.lower()
                or (len(digits) >= 3 and digits in re.sub(r"\D", "", c.phone or ""))]
    return [_out(c) for c in rows]


@router.post("", response_model=ContactOut, status_code=201)
def create_contact(body: ContactCreate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    phone = _phone(body.phone)
    lock_user(db, user)
    too_many(db, Contact, user, MAX_CONTACTS)
    if _find_by_phone(db, user, phone):
        raise ApiError(409, "duplicate_contact")
    c = Contact(id=new_id(), user_id=user.id, name=body.name, phone=phone)
    db.add(c); db.commit(); db.refresh(c)
    return _out(c)


@router.put("/{cid}", response_model=ContactOut)
def update_contact(cid: str, body: ContactUpdate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    lock_user(db, user)
    c = get_owned(db, Contact, cid, user)
    if body.phone is not None:
        phone = _phone(body.phone)
        if _find_by_phone(db, user, phone, skip=c.id):
            raise ApiError(409, "duplicate_contact")
        c.phone = phone
    if body.name is not None:
        c.name = body.name
    db.commit(); db.refresh(c)
    return _out(c)


@router.delete("/{cid}", status_code=204)
def delete_contact(cid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """HIS-74 (decision 06 Dec 2026): the share history is deleted with the contact."""
    c = get_owned(db, Contact, cid, user)
    db.delete(c); db.commit()


def _record(db: Session, user: User, c: Contact, period: str, pages: int) -> ContactOut:
    db.add(ShareHistory(id=new_id(), user_id=user.id, contact_id=c.id,
                        date=today_str(), period=period, pages=pages,
                        created_at=datetime.now(timezone.utc).isoformat(timespec="microseconds")))
    db.commit(); db.refresh(c)
    return _out(c)


@router.post("/share", response_model=ContactOut)
def share(body: ShareIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """HIS-75/76/77: record a share as started; a picked or typed contact not yet listed is
    saved first (matched by number, so never twice)."""
    if body.contact_id:
        c = get_owned(db, Contact, body.contact_id, user)
    else:
        if not body.phone:
            raise ApiError(422, "invalid_phone")
        phone = _phone(body.phone)
        lock_user(db, user)
        c = _find_by_phone(db, user, phone)
        if not c:
            too_many(db, Contact, user, MAX_CONTACTS)
            c = Contact(id=new_id(), user_id=user.id, name=body.name or phone, phone=phone)
            db.add(c); db.flush()
    return _record(db, user, c, body.period, body.pages)


@router.post("/{cid}/share", response_model=ContactOut)
def record_share(cid: str, period: str = Query(..., min_length=1, max_length=60),
                 pages: int = Query(6, ge=1, le=6), db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    c = get_owned(db, Contact, cid, user)
    return _record(db, user, c, period, pages)
