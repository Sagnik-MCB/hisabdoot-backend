from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.core.scope import get_owned, lock_user, q, too_many
from app.core.security import new_id
from app.models.account import Account
from app.models.recurring import RecurringEntry
from app.services.recurring_cleanup import drop_recurring
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.account import AccountCreate, AccountOut, AccountUpdate
from app.services.calc import account_balance

router = APIRouter(prefix="/accounts", tags=["accounts"])

MAX_ACCOUNTS = 100   # 3rd break test 10 Dec 2026


def _out(acc: Account, db: Session) -> AccountOut:
    return AccountOut(id=acc.id, name=acc.name, type=acc.type, opening=acc.opening,
                      active=acc.active is not False, sort_order=acc.sort_order or 0,
                      balance=account_balance(db, acc.user_id, acc.id))


@router.get("", response_model=List[AccountOut])
def list_accounts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_out(a, db) for a in q(db, Account, user).order_by(Account.sort_order).all()]


@router.post("", response_model=AccountOut, status_code=201)
def create_account(body: AccountCreate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    lock_user(db, user)
    too_many(db, Account, user, MAX_ACCOUNTS)
    n = q(db, Account, user).count()
    acc = Account(id=new_id(), user_id=user.id, name=body.name, type=body.type,
                  opening=body.opening, sort_order=n, active=True)
    db.add(acc); db.commit(); db.refresh(acc)
    return _out(acc, db)


@router.put("/{acc_id}", response_model=AccountOut)
@router.patch("/{acc_id}", response_model=AccountOut)
def update_account(acc_id: str, body: AccountUpdate, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    acc = get_owned(db, Account, acc_id, user)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(acc, k, v)
    db.commit(); db.refresh(acc)
    return _out(acc, db)


@router.delete("/{acc_id}", status_code=204)
def delete_account(acc_id: str, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    acc = get_owned(db, Account, acc_id, user)
    used = q(db, Transaction, user).filter((Transaction.acc == acc_id) | (Transaction.to_acc == acc_id)).count()
    if used:
        raise ApiError(409, "account_in_use", count=used)
    # Recurring entries were removed from the app (07 Dec 2026): old ones go with the account
    drop_recurring(db, user, RecurringEntry.acc == acc_id)
    db.delete(acc); db.commit()
