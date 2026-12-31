import base64
import binascii
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_strong_unlock, ensure_unlocked, get_current_user, unlock_method, unlock_state
from app.core.errors import ApiError
from app.core.scope import check_refs, get_owned, q
from app.core.security import new_id
from app.models.account import Account
from app.models.category import Category, Subcategory
from app.models.plan import MonthlyPlan, PlanItem
from app.models.transaction import EntryPhoto, Transaction, TransactionTrash
from app.models.user import User
from app.schemas.transaction import (PHOTO_MAX_B64, PHOTO_MIMES, PhotoIn, PhotoOut, PreviewIn, PreviewItem,
                                     PreviewOut, PreviewSide, TransactionCreate,
                                     TransactionOut, TransactionUpdate)
from app.services.calc import (forecast_es, formula_es, get_plan, hid_item, hidden_item_ids, reveal_sel, is_hidden, item_stats,
                               mk_of, require_plan,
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
        # Income may be linked to an estimate item too (decision 13 Dec 2026): it counts
        # against that item's spending, like a refund.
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
        # 31 Dec 2026: one estimate across months ("id1,id2"), or "none" for Unplanned entries
        ids = [x.strip() for x in item_id.split(",") if x.strip()][:50]
        want = [x for x in ids if x != "none"]
        cond = Transaction.item_id.in_(want) if want else None
        if "none" in ids:
            unplanned = Transaction.item_id.is_(None) & (Transaction.type != "transfer")
            cond = unplanned if cond is None else (cond | unplanned)
        if cond is not None:
            qq = qq.filter(cond)
    if min_amt is not None:
        qq = qq.filter(Transaction.amt >= min_amt)
    if max_amt is not None:
        qq = qq.filter(Transaction.amt <= max_amt)
    sel = reveal_sel(db)
    if not inc_hidden or sel is not None:
        hid = hidden_item_ids(db, user.id)  # HD-05: entries of a hidden plan item are hidden too
        visible = Transaction.hidden == False  # noqa: E712
        if hid:
            visible = visible & or_(Transaction.item_id.is_(None), Transaction.item_id.notin_(hid))
        if inc_hidden:
            # 13 Dec 2026: only the hidden entries the user picked, or those of a picked item
            picked = [c for c in (Transaction.id.in_(sel[1]) if sel[1] else None,
                                  Transaction.item_id.in_(sel[0]) if sel[0] else None) if c is not None]
            if picked:
                visible = or_(visible, *picked)
        qq = qq.filter(visible)
    qq = qq.order_by(Transaction.date.desc(), Transaction.time.desc(), Transaction.id)
    if not (text and text.strip()) and not (tag and tag.strip()):
        # HIS-97: count and page in SQL; no need to load 20,000 rows for one screen
        response.headers["X-Total-Count"] = str(qq.count())
        if offset:
            qq = qq.offset(offset)
        if limit:
            qq = qq.limit(limit)
        return _with_photo_flags(db, user, qq.all())
    txns = qq.all()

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
    return _with_photo_flags(db, user, txns[offset:offset + limit] if limit else txns[offset:])


def _with_photo_flags(db: Session, user: User, txns: list) -> list:
    """HIS-79: has_photo for a page of entries in one query; also item_hidden (HD-05)."""
    if txns:
        hid = hidden_item_ids(db, user.id)
        for t in txns:
            t.item_hidden = bool(t.item_id and t.item_id in hid)
        ids = [t.id for t in txns]
        have = set()
        for i in range(0, len(ids), 500):
            have |= {r for (r,) in q(db, EntryPhoto, user).filter(EntryPhoto.txn_id.in_(ids[i:i + 500]))
                     .with_entities(EntryPhoto.txn_id).all()}
        for t in txns:
            t.has_photo = t.id in have
    return txns


@router.get("/tags", response_model=List[str])
def list_tags(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """HIS-94: distinct tags on visible entries, for the report filter (case-insensitive)."""
    seen: dict = {}
    hid = hidden_item_ids(db, user.id)
    rows = (q(db, Transaction, user).filter(Transaction.hidden == False)  # noqa: E712
            .with_entities(Transaction.tags, Transaction.item_id).all())
    for tags, item in rows:
        if item in hid:
            continue
        for g in tags or []:
            if g and g.lower() not in seen:
                seen[g.lower()] = g
    return sorted(seen.values(), key=str.lower)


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


def _item_view(s: dict, it: PlanItem) -> dict:
    left = 0 if it.done else (s["limit"] - s["today_spent"] if it.type == "daily" else s["remaining"])
    return {"spent": s["X"], "remaining": s["remaining"], "limit": s["limit"], "can": s["can"],
            "today_left": left, "forecast": s["F"], "status": s["status"]}


@router.post("/preview", response_model=PreviewOut)
def preview_transaction(body: PreviewIn, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    """HIS-86 (ES-07): the effect of an entry before it is saved, from the same engine that
    saves it. The entry is written inside the request's transaction, measured, and rolled
    back: nothing is saved and no alert is raised."""
    data = _clean_refs(body.model_dump(exclude={"id", "replace_id"}))
    old = None
    if body.replace_id:
        old = _get_visible(db, user, body.replace_id, unlocked)
        data = {**_row_of(old), **{k: v for k, v in data.items() if v is not None or k in REF_FIELDS}}
        data.pop("id", None); data.pop("user_id", None)
    data.update(_normalise(db, user, data))
    mk = mk_of(data["date"])
    plan = require_plan(db, user.id, data["date"])
    item_ids = [i for i in {data.get("item_id"), old.item_id if old else None} if i]
    # Checklist run 10 Dec 2026: while hidden data is shown, a hidden item is previewed too
    # (figures as if never hidden); its name goes out encrypted for the phone to open.
    items = {it.id: it for it in plan.items if it.id in item_ids and not it.removed and not hid_item(db, it)}

    def side():
        return (PreviewSide(formula_es=formula_es(db, user.id, mk), forecast_es=forecast_es(db, user.id, mk)),
                {i: _item_view(item_stats(db, user.id, mk, it), it) for i, it in items.items()})
    try:
        b, b_items = side()
        if old is not None:
            for k, v in data.items():
                if k in Transaction.__table__.columns:
                    setattr(old, k, v)
        else:
            db.add(Transaction(id=new_id(), user_id=user.id,
                               **{k: v for k, v in data.items() if k in Transaction.__table__.columns}))
        db.flush()
        a, a_items = side()
    finally:
        db.rollback()   # nothing changes until the entry is saved (ES-07)
    return PreviewOut(month_key=mk, before=b, after=a,
                      items=[PreviewItem(id=i, name=it.name, enc_name=it.enc_name if it.hidden else None,
                                         before=b_items[i], after=a_items[i])
                             for i, it in items.items()])


def _get_visible(db: Session, user: User, txn_id: str, unlocked: bool) -> Transaction:
    t = get_owned(db, Transaction, txn_id, user)
    if is_hidden(t, db):
        ensure_unlocked(unlocked)
    return t


@router.get("/{txn_id}", response_model=TransactionOut)
def get_transaction(txn_id: str, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    return _with_photo_flags(db, user, [_get_visible(db, user, txn_id, unlocked)])[0]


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
    will_hide_now = bool(merged.get("hidden")) or (merged.get("item_id") in hidden_item_ids(db, user.id))
    if will_hide_now and not was_hidden:
        p = q(db, EntryPhoto, user).filter(EntryPhoto.txn_id == t.id).first()
        if p is not None and not p.enc:   # HIS-79: encrypt the photo before hiding the entry
            raise ApiError(409, "photo_not_encrypted")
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
    return _with_photo_flags(db, user, [t])[0]


# ── delete / undo (HIS-26) ───────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _purge_trash(db: Session, user: User) -> None:
    cutoff = (datetime.now(timezone.utc) - TRASH_TTL).isoformat(timespec="seconds")
    old = q(db, TransactionTrash, user).filter(TransactionTrash.deleted_at < cutoff)
    ids = [i for (i,) in old.with_entities(TransactionTrash.id).all()]
    if ids:   # HIS-79: a photo outlives its entry only while the entry can be undone
        q(db, EntryPhoto, user).filter(EntryPhoto.txn_id.in_(ids)).delete(synchronize_session=False)
    old.delete(synchronize_session=False)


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
    try:
        db.commit()
    except IntegrityError:   # break testing 09 Dec 2026: two undo taps at once
        db.rollback()
        raise ApiError(409, "already_exists")
    db.refresh(t)
    fresh = run_checks(db, user.id, mk, prev)
    db.refresh(t)
    t.new_alerts = fresh   # HIS-38: shown once as a toast
    return _with_photo_flags(db, user, [t])[0]


# ── bill photo (HIS-79) ──────────────────────────────────────────────────────

@router.put("/{txn_id}/photo", response_model=PhotoOut)
def put_photo(txn_id: str, body: PhotoIn, db: Session = Depends(get_db),
              user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    if body.mime not in PHOTO_MIMES:
        raise ApiError(422, "photo_type")
    # An encrypted photo is allowed on any entry (the app encrypts before hiding an entry);
    # a hidden entry only takes ciphertext (HD-11: the server never sees it plain).
    enc = bool(body.enc_data)
    blob = body.enc_data if enc else body.data
    if not blob:
        raise ApiError(422, "photo_required")
    if not enc and is_hidden(t, db):
        raise ApiError(422, "photo_must_be_encrypted")
    if len(blob) > PHOTO_MAX_B64:
        raise ApiError(413, "photo_too_large")
    try:   # break testing 09 Dec 2026: only real base64 is stored
        base64.b64decode(blob, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(422, "photo_invalid")
    p = q(db, EntryPhoto, user).filter(EntryPhoto.txn_id == t.id).first()
    if p is None:
        p = EntryPhoto(id=new_id(), user_id=user.id, txn_id=t.id, created_at=_now_iso())
        db.add(p)
    p.mime, p.data, p.enc, p.created_at = body.mime, blob, enc, _now_iso()
    db.commit()
    return _photo_out(p)


def _photo_out(p: EntryPhoto) -> PhotoOut:
    return PhotoOut(txn_id=p.txn_id, mime=p.mime,
                    data=None if p.enc else p.data, enc_data=p.data if p.enc else None)


@router.get("/{txn_id}/photo", response_model=PhotoOut)
def get_photo(txn_id: str, db: Session = Depends(get_db),
              user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    p = q(db, EntryPhoto, user).filter(EntryPhoto.txn_id == t.id).first()
    if p is None:
        raise ApiError(404, "no_photo")
    return _photo_out(p)


@router.delete("/{txn_id}/photo", status_code=204)
def delete_photo(txn_id: str, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    t = _get_visible(db, user, txn_id, unlocked)
    q(db, EntryPhoto, user).filter(EntryPhoto.txn_id == t.id).delete(synchronize_session=False)
    db.commit()
