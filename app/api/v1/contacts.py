from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.scope import get_owned, q
from app.core.security import new_id
from app.models.contact import Contact, ShareHistory
from app.models.user import User
from app.schemas.contact import ContactCreate, ContactOut, ContactUpdate
from app.services.calc import today_str

router = APIRouter(prefix="/contacts", tags=["contacts"])


@router.get("", response_model=List[ContactOut])
def list_contacts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return q(db, Contact, user).order_by(Contact.name).all()


@router.post("", response_model=ContactOut, status_code=201)
def create_contact(body: ContactCreate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    c = Contact(id=new_id(), user_id=user.id, name=body.name, phone=body.phone)
    db.add(c); db.commit(); db.refresh(c)
    return c


@router.put("/{cid}", response_model=ContactOut)
def update_contact(cid: str, body: ContactUpdate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    c = get_owned(db, Contact, cid, user)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return c


@router.delete("/{cid}", status_code=204)
def delete_contact(cid: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = get_owned(db, Contact, cid, user)
    db.delete(c); db.commit()


@router.post("/{cid}/share", response_model=ContactOut)
def record_share(cid: str, period: str, pages: int = 6, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    c = get_owned(db, Contact, cid, user)
    db.add(ShareHistory(id=new_id(), user_id=user.id, contact_id=c.id,
                        date=today_str(), period=period, pages=pages))
    db.commit(); db.refresh(c)
    return c
