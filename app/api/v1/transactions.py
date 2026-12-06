from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_strong_unlock, ensure_unlocked, get_current_user, unlock_method, unlock_state
from app.core.errors import ApiError
from app.core.scope import check_refs, get_owned, q
from app.core.security import new_id
from app.models.account import Account
from app.models.category import Category, Subcategory
from app.models.plan import MonthlyPlan, PlanItem
from app.models.transaction import Transaction, TransactionTrash
from app.models.user import User
from app.schemas.transaction import TransactionCreate, TransactionOut, TransactionUpdate
from app.services.calc import (formula_es, hidden_item_ids, is_hidden, mk_of, require_plan,
                               run_checks, today_str)

router = APIRouter(prefix="/transactions", tags=["transactions"])

REF_FIELDS = ("acc", "to_acc", "cat", "sub", "item_id", "rec_id")
TRASH_TTL = timedelta(days=1)


def _clean_refs(data: dict) -> dict:
    for k in REF_FIELDS:
        if k in data and data[k] == "":
            data[k] = None
    return data


def _normalise(db: Session, user: User, row: dict) -> dict:
    """HIS-22/23/25 rules on the final state of an entry. Returns the fields to force."""
    forced: dict = {}
    if row["date"] > today_str():
        raise ApiError(422, "future_date")
    if row["type"] == "transfer":
        if not row.get("to_acc"):
            raise ApiError(422, "to_acc_required")
        if row["to_acc"] == row.get("acc"):
            raise ApiError(422, "transfer_same_account")
        # a transfer is neither income nor expense (AC-02): no category, item or one-off
        forced.update(cat=None, sub=None, item_id=None, oneoff=False)
    else:
        forced["to_acc"] = None
        if row["type"] == "income":
            forced["item_id"] = None
    final = {**row, **forced}
    check_refs(db, user, **{k: final.get(k) for k in REF_FIELDS})
    if final.get("sub"):
        if not final.get("cat"):
            raise ApiError(422, "sub_without_cat")
        s = db.get(Subcategory, final["sub"])
        if s.category_id != final["cat"]:
            raise ApiError(422, "sub_not_in_cat")
    if final.get("cat"):
        c = db.get(Category, final["cat"])
        if c.kind != final["type"]:
            raise ApiError(422, "cat_kind_mismatch")
    if final.get("item_id"):
        it = db.get(PlanItem, final["item_id"])
        plan = db.get(MonthlyPlan, it.plan_id)
        if it.removed or plan is None or plan.month_key != mk_of(final["date"]):
            raise ApiError(422, "item_not_in_month")
    return forced


def _row_of(t: Transaction) -> dict:
    return {c.name: getattr(t, c.name) for c in Transaction.__table__.columns}


# ── list / search (HIS-27) ───────────────────────────────────────────────────

def _name_ids(db: Session, user: User, model, needle: str) -> set:
    return {i for (i, n) in q(db, model, user).with_entities(model.id, model.name).all()
            if needle in (n or "").lower()}


@router.get("", response_model=List[TransactionOut])
def list_transactions(
    response: Response,
    type: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    cat: Optional[str] = None,
    sub: Optional[str] = None,
    acc: Optional[str] = None,
    item_id: Optional[str] = None,
    text: Optional[str] = None,
    tag: Optional[str] = None,
    min_amt: Optional[int] = None,
    max_amt: Optional[int] = None,
    inc_hidden: bool = False,
    limit: Optional[int] = Query(None, ge=1, le=1000),  # None = all
    offset: int = Query(0, ge=0),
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
    if sub:
        qq = qq.filter(Transaction.sub == sub)
    if acc:
        qq = qq.filter((Transaction.acc == acc) | (Transaction.to_acc == acc))
    if item_id:
        qq = qq.filter(Transaction.item_id == item_id)
    if min_amt is not None:
        qq = qq.filter(Transaction.amt >= min_amt)
    if max_amt is not None:
        qq = qq.filter(Transaction.amt <= max_amt)
    if not inc_hidden:
        qq = qq.filter(Transaction.hidden == False)  # noqa: E712
        hid = hidden_item_ids(db, user.id)  # HD-05: entries of a hidden plan item are hidden too
        if hid:
            qq = qq.filter(or_(Transaction.item_id.is_(None), Transaction.item_id.notin_(hid)))
    txns = qq.order_by(Transaction.date.desc(), Transaction.time.desc(), Transaction.id).all()

    # Text and tag matching run in Python: tags are a JSON list (same on Postgres and SQLite)
    # and names live in other tables. Encrypted notes are matched on the client after decrypt.
    if text and text.strip():
        needle = text.strip().lower()
        cats = _name_ids(db, user, Category, needle)
        subs = _name_ids(db, user, Subcategory, needle)
        accs = _name_ids(db, user, Account, needle)
        txns = [t for t in txns
                if needle in (t.note or "").lower()
                or t.cat in cats or t.sub in subs or t.acc in accs or t.to_acc in accs
                or any(needle in (g or "").lower() for g in (t.tags or []))]
    if tag and tag.strip():
        tl = tag.strip().lower()
        txns = [t for t in txns if any(tl == (g or "").lower() for g in (t.tags or []))]

    response.headers["X-Total-Count"] = str(len(txns))
    return txns[offset:offset + limit] if limit else txns[offset:]


# ── create / read / update ───────────────────────────────────────────────────

@router.post("", response_model=TransactionOut, status_code=201)
def create_transaction(body: TransactionCreate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    data = _clean_refs(body.model_dump(exclude={"id"}))
    if data.get("note") is None or data.get("enc_note"):
        data["note"] = ""   # HIS-18: an encrypted note never keeps a plaintext copy
    data.update(_normalise(db, user, data))
    require_plan(db, user.id, data["date"])
    mk = mk_of(data["date"])
    prev = formula_es(db, user.id, mk)
    t = Transaction(id=new_id(), user_id=user.id, **data)
    db.add(t); db.commit(); db.refresh(t)
    fresh = run_checks(db, user.id, mk, prev)
    db.refresh(t)
    t.new_alerts = fresh   # HIS-38: shown once as a toast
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
                       user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state),
                       method: Optional[str] = Depends(unlock_method)):
    t = _get_visible(db, user, txn_id, unlocked)
    was_hidden = is_hidden(t, db)
    data = _clean_refs(body.model_dump(exclude_unset=True))
    # null clears a reference (HIS-26: edit can remove a category or estimate item)
    data = {k: v for k, v in data.items() if v is not None or k in REF_FIELDS or k.startswith("enc_")}
    if "acc" in data and data["acc"] is None:
        data.pop("acc")  # acc is mandatory
    if data.get("enc_note"):
        data["note"] = ""   # HIS-18: hiding/encrypting wipes the plaintext note
    elif "enc_note" in data and data["enc_note"] is None and body.note is not None:
        data["note"] = body.note  # unhide: plaintext comes back from the client
    if "cat" in data and "sub" not in data and data["cat"] != t.cat:
        data["sub"] = None  # a new category drops the old subcategory
    merged = {**_row_of(t), **data}
    data.update(_normalise(db, user, merged))
    if mk_of(merged["date"]) != mk_of(t.date):
        require_plan(db, user.id, merged["date"])   # moving into a month needs its plan
    if was_hidden:   # HIS-48: unhiding (flag off, or moved off a hidden item) needs a strong unlock
        will_hide = bool(merged.get("hidden")) or (merged.get("item_id") in hidden_item_ids(db, user.id))
        if not will_hide:
            ensure_strong_unlock(method)
    old_mk = mk_of(t.date)
    prev = formula_es(db, user.id, old_mk)
    for k, v in data.items():
        setattr(t, k, v)
    db.commit(); db.refresh(t)
    new_mk = mk_of(t.date)
    fresh = run_checks(db, user.id, new_mk, prev)
    if old_mk != new_mk:
        run_checks(db, user.id, old_mk)
    db.refresh(t)
    t.new_alerts = fresh
    return t


# ── delete / undo (HIS-26) ───────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _purge_trash(db: Session, user: User) -> None:
    cutoff = (datetime.now(timezone.utc) - TRASH_TTL).isoformat(timespec="seconds")
    q(db, TransactionTrash, user).filter(TransactionTrash.deleted_at < cutoff).delete(
        synchronize_session=False)


@router.delete("/{txn_id}", status_code=204)
def delete_transaction(txn_id: str, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    mk = mk_of(t.date)
    prev = formula_es(db, user.id, mk)
    _purge_trash(db, user)
    old = q(db, TransactionTrash, user).filter(TransactionTrash.id == t.id).first()
    if old:
        db.delete(old)
        db.flush()
    db.add(TransactionTrash(id=t.id, user_id=user.id, data=_row_of(t), deleted_at=_now_iso()))
    db.delete(t); db.commit()
    run_checks(db, user.id, mk, prev)


@router.post("/{txn_id}/restore", response_model=TransactionOut)
def restore_transaction(txn_id: str, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    """Undo a delete: the entry comes back with the same id, so saving changes keyed on it
    (t:<id>) line up again and a pending reversal is withdrawn."""
    tr = get_owned(db, TransactionTrash, txn_id, user)
    if db.get(Transaction, txn_id) is not None:
        raise ApiError(409, "already_exists")
    data = {k: v for k, v in (tr.data or {}).items() if k in Transaction.__table__.columns}
    data["user_id"] = user.id
    try:
        check_refs(db, user, **{k: data.get(k) for k in REF_FIELDS})
    except ApiError as e:
        raise ApiError(409, "restore_ref_missing", field=e.detail.replace("_not_found", ""))
    t = Transaction(**data)
    if is_hidden(t, db):
        ensure_unlocked(unlocked)
    mk = mk_of(t.date)
    prev = formula_es(db, user.id, mk)
    db.add(t)
    db.delete(tr)
    db.commit(); db.refresh(t)
    fresh = run_checks(db, user.id, mk, prev)
    db.refresh(t)
    t.new_alerts = fresh   # HIS-38: shown once as a toast
    return t
