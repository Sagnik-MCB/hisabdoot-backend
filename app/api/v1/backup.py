"""HIS-13 backup: user-scoped export, validated all-or-nothing import.

Export/import both require unlock (HD-10). The client wraps the JSON in its own
encrypted .hdbak container; the server only sees this JSON."""
import re
from datetime import date as _date
from typing import Any, Dict, List, Optional, Type

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, ValidationError, create_model
from sqlalchemy import JSON, Boolean, Integer
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_unlocked
from app.core.errors import ApiError
from app.models import (Account, Alert, AppSettings, Category, Contact, ExceededRecord,
                        MonthlyPlan, PlanChange, PlanItem, RecurringEntry, ShareHistory,
                        Subcategory, Transaction, TransactionTrash, EntryPhoto)
from app.models.user import User
from app.schemas.plan import MAX_BALANCE, MAX_PAISE, MONTH_RE
from app.schemas.transaction import MAX_AMT, PHOTO_MAX_B64
from app.services.calc import today_str
from app.services.seed import ensure_settings

router = APIRouter(prefix="/backup", tags=["backup"], dependencies=[Depends(require_unlocked)])

BACKUP_VERSION = 2

# file key -> model, in insert (dependency) order
TABLES: List[tuple] = [
    ("accounts", Account), ("categories", Category), ("subcategories", Subcategory),
    ("recurring", RecurringEntry), ("contacts", Contact), ("share_history", ShareHistory),
    ("plans", MonthlyPlan), ("plan_items", PlanItem), ("transactions", Transaction),
    ("plan_changes", PlanChange), ("exceeded", ExceededRecord), ("alerts", Alert),
    ("photos", EntryPhoto),   # HIS-79: bill photos travel in the backup (decision 06 Dec 2026)
]

# Settings fields that travel in a backup. Security material (hashes, keys, lockout) never does.
SETTINGS_FIELDS = ["theme", "rem_count", "rem_start", "rem_gap", "rem_morning", "rem_tone", "rem_tone_name",
                   "rem_perms", "backup_auto", "backup_last_at", "backup_last_kind",
                   "phone_face", "morning_pending", "days", "last_choice"]

ACCOUNT_TYPE_MAP = {"cash": "cash", "upi": "upi", "card": "card", "credit": "card",
                    "credit card": "card", "wallet": "wallet"}


def _row_schema(model) -> Type[BaseModel]:
    fields: Dict[str, Any] = {}
    for c in model.__table__.columns:
        if c.name == "user_id":
            continue
        if isinstance(c.type, Integer):
            t: Any = StrictInt
        elif isinstance(c.type, Boolean):
            t = StrictBool
        elif isinstance(c.type, JSON):
            t = Any
        else:
            t = str
        required = c.primary_key or (not c.nullable and c.default is None)
        fields[c.name] = (t, ...) if required else (Optional[t], None)
    return create_model(f"{model.__name__}Row", __config__=ConfigDict(extra="ignore"), **fields)


ROW_SCHEMAS = {key: _row_schema(model) for key, model in TABLES}


def _to_dict(row) -> dict:
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name != "user_id"}


@router.post("/export")
def export_backup(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    data = {key: [_to_dict(r) for r in db.query(model).filter(model.user_id == user.id).all()]
            for key, model in TABLES}
    s = ensure_settings(db, user.id)
    data["settings"] = {k: getattr(s, k) for k in SETTINGS_FIELDS}
    s.backup_last_at = today_str()
    s.backup_last_kind = "Manual"
    db.commit()
    return {"version": BACKUP_VERSION, "exported_at": today_str(), "data": data}


def _invalid(msg: str, **extra) -> ApiError:
    return ApiError(422, "invalid_backup", reason=msg, **extra)


INT_LIMIT = 10 ** 15   # any whole number in a backup; far below Postgres BIGINT


def _day(v: Any) -> bool:
    try:
        return isinstance(v, str) and len(v) == 10 and _date.fromisoformat(v).year >= 2000
    except ValueError:
        return False


def _check_values(out: Dict[str, List[dict]]) -> None:
    """Break testing 09 Dec 2026: a backup with a negative amount, a bad date or type, or a
    month like "zz" was imported and then made the app show wrong figures or fail (500).
    Every row must follow the same rules as the app's own forms."""
    for key, rows in out.items():
        for i, r in enumerate(rows):
            for col, v in r.items():
                if isinstance(v, int) and not isinstance(v, bool) and abs(v) > INT_LIMIT:
                    raise _invalid(f"{key}[{i}].{col} is too large")
    for i, t in enumerate(out["transactions"]):
        where = f"transactions[{i}]"
        if t.get("type") not in ("income", "expense", "transfer"):
            raise _invalid(f"{where}.type")
        if not (isinstance(t.get("amt"), int) and 0 < t["amt"] <= MAX_AMT):
            raise _invalid(f"{where}.amt")
        if not _day(t.get("date")):
            raise _invalid(f"{where}.date")
        if t.get("time") is not None and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", t["time"]):
            raise _invalid(f"{where}.time")
        if t["type"] == "transfer" and (not t.get("to_acc") or t["to_acc"] == t.get("acc")):
            raise _invalid(f"{where}.to_acc")
    for i, p in enumerate(out["plans"]):
        if not isinstance(p.get("month_key"), str) or not re.fullmatch(MONTH_RE, p["month_key"]):
            raise _invalid(f"plans[{i}].month_key")
        for col in ("M", "M0"):
            v = p.get(col)
            if v is not None and not -MAX_BALANCE <= v <= MAX_BALANCE:
                raise _invalid(f"plans[{i}].{col}")
    for i, it in enumerate(out["plan_items"]):
        for col in ("E", "plan_e"):
            v = it.get(col)
            if v is not None and not 0 <= v <= MAX_PAISE:
                raise _invalid(f"plan_items[{i}].{col}")
        if it.get("due") is not None and not 1 <= it["due"] <= 31:
            raise _invalid(f"plan_items[{i}].due")
    for i, a in enumerate(out["accounts"]):
        if a.get("opening") is not None and a["opening"] > MAX_BALANCE:
            raise _invalid(f"accounts[{i}].opening")
    for i, r in enumerate(out["recurring"]):
        if (r.get("type") not in ("income", "expense") or not isinstance(r.get("amt"), int)
                or not 0 < r["amt"] <= MAX_AMT or not _day(r.get("start"))):
            raise _invalid(f"recurring[{i}]")
        sk = r.get("skipped")
        if sk is not None and (not isinstance(sk, str) or len(sk) > 5000
                               or not all(_day(x) for x in sk.split(",") if x)):
            raise _invalid(f"recurring[{i}].skipped")


def _validate(raw: dict) -> Dict[str, List[dict]]:
    if not isinstance(raw, dict):
        raise _invalid("not an object")
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw  # v2 or legacy flat v1
    out: Dict[str, List[dict]] = {}
    for key, _model in TABLES:
        rows = data.get(key) or []
        if not isinstance(rows, list):
            raise _invalid(f"{key} must be a list")
        parsed = []
        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                raise _invalid(f"{key}[{i}] must be an object")
            try:
                parsed.append(ROW_SCHEMAS[key](**r).model_dump())
            except ValidationError as e:
                raise _invalid(f"{key}[{i}]", errors=e.errors(include_url=False, include_context=False))
        ids = [p["id"] for p in parsed]
        if len(ids) != len(set(ids)):
            raise _invalid(f"duplicate ids in {key}")
        out[key] = parsed
    if not any(out.values()):
        raise _invalid("backup is empty")
    # 3rd break test 10 Dec 2026: the same limits as adding them one by one
    from collections import Counter
    from app.api.v1.accounts import MAX_ACCOUNTS
    from app.api.v1.categories import MAX_CATEGORIES, MAX_SUBS
    from app.api.v1.contacts import MAX_CONTACTS
    for key, n in (("categories", MAX_CATEGORIES), ("accounts", MAX_ACCOUNTS), ("contacts", MAX_CONTACTS)):
        if len(out.get(key) or []) > n:
            raise _invalid(f"too many {key}", limit=n)
    if any(c > MAX_SUBS for c in Counter(s.get("category_id") for s in out.get("subcategories") or []).values()):
        raise _invalid("too many subcategories", limit=MAX_SUBS)

    for t in out["transactions"]:
        for col in ("cat", "sub", "to_acc", "item_id", "rec_id"):
            if t.get(col) == "":
                t[col] = None
    for a in out["accounts"]:
        a["type"] = ACCOUNT_TYPE_MAP.get((a.get("type") or "").strip().lower(), "bank")
        if a.get("opening") is not None and a["opening"] < 0:
            raise _invalid("negative opening balance")

    ids = {key: {r["id"] for r in rows} for key, rows in out.items()}

    def ref(key: str, col: str, target: str, nullable: bool = True):
        for r in out[key]:
            v = r.get(col)
            if v is None and nullable:
                continue
            if v not in ids[target]:
                raise _invalid(f"{key}.{col} references unknown id {v!r}")

    ref("subcategories", "category_id", "categories", nullable=False)
    ref("recurring", "cat", "categories", nullable=False)
    ref("recurring", "acc", "accounts", nullable=False)
    ref("share_history", "contact_id", "contacts", nullable=False)
    for key in ("plan_items", "plan_changes", "exceeded", "alerts"):
        ref(key, "plan_id", "plans", nullable=False)
    ref("transactions", "acc", "accounts", nullable=False)
    ref("transactions", "to_acc", "accounts")
    ref("transactions", "cat", "categories")
    ref("transactions", "sub", "subcategories")
    ref("transactions", "item_id", "plan_items")
    ref("transactions", "rec_id", "recurring")
    ref("photos", "txn_id", "transactions", nullable=False)
    txn_ids = [p["txn_id"] for p in out["photos"]]
    if len(txn_ids) != len(set(txn_ids)):
        raise _invalid("two photos for one entry")
    for p in out["photos"]:
        if len(p["data"]) > PHOTO_MAX_B64:
            raise _invalid("photo too large")
    months = [p["month_key"] for p in out["plans"]]
    if len(months) != len(set(months)):
        raise _invalid("duplicate month_key in plans")
    _check_values(out)
    out["_settings"] = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    return out


@router.post("/import")
def import_backup(raw: dict = Body(...), db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    data = _validate(raw)  # nothing touched until the whole file validated
    try:
        # delete only this user's rows, children first
        for _key, model in reversed(TABLES):
            db.query(model).filter(model.user_id == user.id).delete(synchronize_session=False)
        # undo trash refers to the replaced data; restoring it later would mix two datasets
        db.query(TransactionTrash).filter(TransactionTrash.user_id == user.id).delete(
            synchronize_session=False)
        # photos of entries waiting in the trash go too (the backup's photos come back below)
        db.query(EntryPhoto).filter(EntryPhoto.user_id == user.id).delete(synchronize_session=False)
        db.flush()
        # ids are global primary keys: refuse rows whose id belongs to another user
        for key, model in TABLES:
            row_ids = [r["id"] for r in data[key]]
            if row_ids and db.query(model.id).filter(model.id.in_(row_ids)).first():
                raise ApiError(409, "backup_id_conflict", table=key)
        for key, model in TABLES:
            for r in data[key]:
                # drop None so column defaults apply (e.g. time, tags)
                db.add(model(**{k: v for k, v in r.items() if v is not None}, user_id=user.id))
            db.flush()
        s = ensure_settings(db, user.id)
        for k in SETTINGS_FIELDS:
            v = data["_settings"].get(k)
            if v is None:
                continue
            col_t = AppSettings.__table__.columns[k].type
            ok = (isinstance(v, dict) if isinstance(col_t, JSON)
                  else isinstance(v, bool) if isinstance(col_t, Boolean)
                  else (isinstance(v, int) and not isinstance(v, bool)) if isinstance(col_t, Integer)
                  else isinstance(v, str))
            if ok:
                setattr(s, k, v)
        db.commit()
    except ApiError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise _invalid("integrity error")
    except Exception:
        db.rollback()
        raise
    return {"imported": True, "exported_at": raw.get("exported_at"),
            "counts": {key: len(data[key]) for key, _ in TABLES}}
