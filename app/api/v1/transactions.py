from typing import List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_unlocked, get_current_user, unlock_state
from app.core.scope import check_refs, get_owned, q
from app.core.security import new_id
from app.models.category import Subcategory
from app.models.transaction import Transaction
from app.models.user import User
from app.core.errors import ApiError
from app.schemas.transaction import TransactionCreate, TransactionOut, TransactionUpdate
from app.services.calc import formula_es, hidden_item_ids, is_hidden, mk_of, run_checks

router = APIRouter(prefix="/transactions", tags=["transactions"])

REF_FIELDS = ("acc", "to_acc", "cat", "sub", "item_id", "rec_id")


def _clean_refs(data: dict) -> dict:
    for k in REF_FIELDS:
        if k in data and data[k] == "":
            data[k] = None
    return data


def _validate_refs(db: Session, user: User, data: dict) -> None:
    check_refs(db, user, **{k: data.get(k) for k in REF_FIELDS if k in data})
    if data.get("sub") and data.get("cat"):
        s = db.get(Subcategory, data["sub"])
        if s and s.category_id != data["cat"]:
            raise ApiError(422, "sub_not_in_cat")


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
    user: User = Depends(get_current_user),
    unlocked: bool = Depends(unlock_state),
):
    if inc_hidden:
        ensure_unlocked(unlocked)
    qq = q(db, Transaction, user)
    if type:
        qq = qq.filter(Transaction.type == type)
    if from_date:
        qq = qq.filter(Transaction.date >= from_date)
    if to_date:
        qq = qq.filter(Transaction.date <= to_date)
    if cat:
        qq = qq.filter(Transaction.cat == cat)
    if acc:
        qq = qq.filter((Transaction.acc == acc) | (Transaction.to_acc == acc))
    if min_amt is not None:
        qq = qq.filter(Transaction.amt >= min_amt)
    if max_amt is not None:
        qq = qq.filter(Transaction.amt <= max_amt)
    if not inc_hidden:
        qq = qq.filter(Transaction.hidden == False)  # noqa: E712
    txns = qq.order_by(Transaction.date.desc(), Transaction.time.desc()).all()
    if not inc_hidden:  # HD-05: entries linked to a hidden plan item are hidden too
        hid = hidden_item_ids(db, user.id)
        txns = [t for t in txns if t.item_id not in hid]
    if text:
        tl = text.lower()
        txns = [t for t in txns if tl in (t.note or "").lower() or tl in (t.cat or "").lower()]
    if tag:
        txns = [t for t in txns if tag in (t.tags or [])]
    return txns


@router.post("", response_model=TransactionOut, status_code=201)
def create_transaction(body: TransactionCreate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    data = _clean_refs(body.model_dump(exclude={"id"}))
    if data.get("note") is None or data.get("enc_note"):
        data["note"] = ""   # HIS-18: an encrypted note never keeps a plaintext copy
    _validate_refs(db, user, data)
    mk = mk_of(data["date"])
    prev = formula_es(db, user.id, mk)
    t = Transaction(id=new_id(), user_id=user.id, **data)
    db.add(t); db.commit(); db.refresh(t)
    run_checks(db, user.id, mk, prev)
    db.refresh(t)
    return t


def _get_visible(db: Session, user: User, txn_id: str, unlocked: bool) -> Transaction:
    t = get_owned(db, Transaction, txn_id, user)
    if is_hidden(t, db):
        ensure_unlocked(unlocked)
    return t


@router.get("/{txn_id}", response_model=TransactionOut)
def get_transaction(txn_id: str, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    return _get_visible(db, user, txn_id, unlocked)


@router.put("/{txn_id}", response_model=TransactionOut)
@router.patch("/{txn_id}", response_model=TransactionOut)
def update_transaction(txn_id: str, body: TransactionUpdate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    data = _clean_refs(body.model_dump(exclude_unset=True))
    data = {k: v for k, v in data.items() if v is not None or k in REF_FIELDS or k.startswith("enc_")}
    if "acc" in data and data["acc"] is None:
        data.pop("acc")  # acc is mandatory
    if data.get("enc_note"):
        data["note"] = ""   # HIS-18: hiding/encrypting wipes the plaintext note
    elif "enc_note" in data and data["enc_note"] is None and body.note is not None:
        data["note"] = body.note  # unhide: plaintext comes back from the client
    merged = {"cat": t.cat, "sub": t.sub, **data}
    _validate_refs(db, user, {k: merged.get(k) for k in REF_FIELDS if k in data or k in ("cat", "sub")})
    old_mk = mk_of(t.date)
    prev = formula_es(db, user.id, old_mk)
    for k, v in data.items():
        setattr(t, k, v)
    db.commit(); db.refresh(t)
    new_mk = mk_of(t.date)
    run_checks(db, user.id, new_mk, prev)
    if old_mk != new_mk:
        run_checks(db, user.id, old_mk)
    db.refresh(t)
    return t


@router.delete("/{txn_id}", status_code=204)
def delete_transaction(txn_id: str, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    mk = mk_of(t.date)
    prev = formula_es(db, user.id, mk)
    db.delete(t); db.commit()
    run_checks(db, user.id, mk, prev)
