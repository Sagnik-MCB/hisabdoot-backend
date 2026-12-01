import uuid
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional

from app.core.database import get_db
from app.models.transaction import Transaction
from app.schemas.transaction import TransactionCreate, TransactionUpdate, TransactionOut
from app.services.calc import run_checks, mk_of, today_str, formula_es

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.get("", response_model=List[TransactionOut])
def list_transactions(
    type: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    cat: Optional[str] = None,
    acc: Optional[str] = None,
    text: Optional[str] = None,
    tag: Optional[str] = None,
    min_amt: Optional[int] = None,
    max_amt: Optional[int] = None,
    inc_hidden: bool = False,
    db: Session = Depends(get_db),
):
    q = db.query(Transaction)
    if type:
        q = q.filter(Transaction.type == type)
    if from_date:
        q = q.filter(Transaction.date >= from_date)
    if to_date:
        q = q.filter(Transaction.date <= to_date)
    if cat:
        q = q.filter(Transaction.cat == cat)
    if acc:
        q = q.filter((Transaction.acc == acc) | (Transaction.to_acc == acc))
    if min_amt is not None:
        q = q.filter(Transaction.amt >= min_amt)
    if max_amt is not None:
        q = q.filter(Transaction.amt <= max_amt)
    if not inc_hidden:
        q = q.filter(Transaction.hidden == False)  # noqa
    txns = q.order_by(Transaction.date.desc(), Transaction.time.desc()).all()
    if text:
        tl = text.lower()
        txns = [t for t in txns if tl in (t.note or "").lower() or tl in (t.cat or "").lower()]
    if tag:
        txns = [t for t in txns if tag in (t.tags or [])]
    return txns


@router.post("", response_model=TransactionOut, status_code=201)
def create_transaction(body: TransactionCreate, db: Session = Depends(get_db)):
    t = Transaction(
        id=body.id or str(uuid.uuid4())[:8],
        type=body.type, amt=body.amt, date=body.date, time=body.time,
        cat=body.cat, sub=body.sub, acc=body.acc, to_acc=body.to_acc,
        item_id=body.item_id, note=body.note, tags=body.tags,
        hidden=body.hidden, oneoff=body.oneoff, pre_plan=body.pre_plan,
        rec_id=body.rec_id,
    )
    db.add(t); db.commit(); db.refresh(t)
    mk = mk_of(t.date)
    prev = formula_es(db, mk)
    run_checks(db, mk, prev)
    return t


@router.get("/{txn_id}", response_model=TransactionOut)
def get_transaction(txn_id: str, db: Session = Depends(get_db)):
    t = db.query(Transaction).filter(Transaction.id == txn_id).first()
    if not t:
        raise HTTPException(404)
    return t


@router.put("/{txn_id}", response_model=TransactionOut)
def update_transaction(txn_id: str, body: TransactionUpdate, db: Session = Depends(get_db)):
    t = db.query(Transaction).filter(Transaction.id == txn_id).first()
    if not t:
        raise HTTPException(404)
    old_mk = mk_of(t.date)
    prev = formula_es(db, old_mk)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(t, k, v)
    db.commit(); db.refresh(t)
    new_mk = mk_of(t.date)
    run_checks(db, new_mk, prev)
    if old_mk != new_mk:
        run_checks(db, old_mk)
    return t


@router.delete("/{txn_id}", status_code=204)
def delete_transaction(txn_id: str, db: Session = Depends(get_db)):
    t = db.query(Transaction).filter(Transaction.id == txn_id).first()
    if not t:
        raise HTTPException(404)
    mk = mk_of(t.date)
    prev = formula_es(db, mk)
    db.delete(t); db.commit()
    run_checks(db, mk, prev)
