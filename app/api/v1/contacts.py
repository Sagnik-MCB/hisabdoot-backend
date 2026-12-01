import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app.core.database import get_db
from app.models.contact import Contact, ShareHistory
from app.schemas.contact import ContactCreate, ContactUpdate, ContactOut
from app.services.calc import today_str

router = APIRouter(prefix="/contacts", tags=["contacts"])


@router.get("", response_model=List[ContactOut])
def list_contacts(db: Session = Depends(get_db)):
    return db.query(Contact).order_by(Contact.name).all()


@router.post("", response_model=ContactOut, status_code=201)
def create_contact(body: ContactCreate, db: Session = Depends(get_db)):
    c = Contact(id=body.id or str(uuid.uuid4())[:8],
                name=body.name, phone=body.phone)
    db.add(c); db.commit(); db.refresh(c)
    return c


@router.put("/{cid}", response_model=ContactOut)
def update_contact(cid: str, body: ContactUpdate, db: Session = Depends(get_db)):
    c = db.query(Contact).filter(Contact.id == cid).first()
    if not c:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return c


@router.delete("/{cid}", status_code=204)
def delete_contact(cid: str, db: Session = Depends(get_db)):
    c = db.query(Contact).filter(Contact.id == cid).first()
    if not c:
        raise HTTPException(404)
    db.delete(c); db.commit()


@router.post("/{cid}/share")
def record_share(cid: str, period: str, pages: int = 6,
                 db: Session = Depends(get_db)):
    c = db.query(Contact).filter(Contact.id == cid).first()
    if not c:
        raise HTTPException(404)
    h = ShareHistory(id=str(uuid.uuid4())[:8], contact_id=cid,
                     date=today_str(), period=period, pages=pages)
    db.add(h); db.commit()
    db.refresh(c)
    return c
