import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app.core.database import get_db
from app.models.account import Account
from app.schemas.account import AccountCreate, AccountUpdate, AccountOut
from app.services.calc import account_balance

router = APIRouter(prefix="/accounts", tags=["accounts"])


def _out(acc: Account, db: Session) -> AccountOut:
    return AccountOut(
        id=acc.id, name=acc.name, type=acc.type,
        opening=acc.opening, balance=account_balance(db, acc.id)
    )


@router.get("", response_model=List[AccountOut])
def list_accounts(db: Session = Depends(get_db)):
    return [_out(a, db) for a in db.query(Account).order_by(Account.sort_order).all()]


@router.post("", response_model=AccountOut, status_code=201)
def create_account(body: AccountCreate, db: Session = Depends(get_db)):
    acc = Account(id=body.id or str(uuid.uuid4())[:8],
                  name=body.name, type=body.type, opening=body.opening)
    db.add(acc); db.commit(); db.refresh(acc)
    return _out(acc, db)


@router.put("/{acc_id}", response_model=AccountOut)
def update_account(acc_id: str, body: AccountUpdate, db: Session = Depends(get_db)):
    acc = db.query(Account).filter(Account.id == acc_id).first()
    if not acc:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(acc, k, v)
    db.commit(); db.refresh(acc)
    return _out(acc, db)


@router.delete("/{acc_id}", status_code=204)
def delete_account(acc_id: str, db: Session = Depends(get_db)):
    acc = db.query(Account).filter(Account.id == acc_id).first()
    if not acc:
        raise HTTPException(404)
    db.delete(acc); db.commit()
