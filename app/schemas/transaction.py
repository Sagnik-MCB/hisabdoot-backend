from datetime import date as _date
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

TxType = Literal["income", "expense", "transfer"]

# HIS-22: amounts are whole paise above zero; ₹10 crore cap guards against typos and overflow.
MAX_AMT = 10_000_000_000


def _check_date(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    try:
        if len(v) != 10:
            raise ValueError
        _date.fromisoformat(v)
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD")
    return v


def _check_time(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    parts = v.split(":")
    if (len(parts) != 2 or not all(p.isdigit() and len(p) == 2 for p in parts)
            or int(parts[0]) > 23 or int(parts[1]) > 59):
        raise ValueError("time must be HH:MM")
    return v


def _clean_tags(v: Optional[List[str]]) -> Optional[List[str]]:
    if v is None:
        return v
    out: List[str] = []
    for t in v:
        t = (t or "").strip()[:30]
        if t and t.lower() not in (x.lower() for x in out):
            out.append(t)
    return out[:20]


class TransactionCreate(BaseModel):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex
    type: TxType
    amt: int = Field(gt=0, le=MAX_AMT)
    date: str
    time: str = "13:00"
    cat: Optional[str] = None
    sub: Optional[str] = None
    acc: str
    to_acc: Optional[str] = None
    item_id: Optional[str] = None
    rec_id: Optional[str] = None
    note: Optional[str] = Field("", max_length=500)  # null allowed: hidden+encrypted rows send no plaintext
    tags: List[str] = []
    hidden: bool = False
    oneoff: bool = False
    pre_plan: bool = False
    enc_note: Optional[str] = None    # HIS-18: base64 ciphertext, server never decrypts
    enc_photo: Optional[str] = None

    _d = field_validator("date")(_check_date)
    _t = field_validator("time")(_check_time)
    _g = field_validator("tags")(_clean_tags)


class TransactionUpdate(BaseModel):
    type: Optional[TxType] = None
    amt: Optional[int] = Field(None, gt=0, le=MAX_AMT)
    date: Optional[str] = None
    time: Optional[str] = None
    cat: Optional[str] = None
    sub: Optional[str] = None
    acc: Optional[str] = None
    to_acc: Optional[str] = None
    item_id: Optional[str] = None
    note: Optional[str] = Field(None, max_length=500)
    tags: Optional[List[str]] = None
    hidden: Optional[bool] = None
    oneoff: Optional[bool] = None
    rec_id: Optional[str] = None
    enc_note: Optional[str] = None
    enc_photo: Optional[str] = None

    _d = field_validator("date")(_check_date)
    _t = field_validator("time")(_check_time)
    _g = field_validator("tags")(_clean_tags)


class TransactionOut(BaseModel):
    """Output is not validated against the input rules, so legacy rows still load."""
    id: str
    type: str
    amt: int
    date: str
    time: Optional[str] = "13:00"
    cat: Optional[str] = None
    sub: Optional[str] = None
    acc: str
    to_acc: Optional[str] = None
    item_id: Optional[str] = None
    rec_id: Optional[str] = None
    note: Optional[str] = ""
    tags: Optional[List[str]] = []
    hidden: bool = False
    oneoff: Optional[bool] = False
    pre_plan: Optional[bool] = False
    enc_note: Optional[str] = None
    enc_photo: Optional[str] = None
    has_photo: bool = False   # HIS-79: fetch it from GET /transactions/{id}/photo
    # HIS-38: alerts raised by this save, e.g. [{"item_id": "...", "level": "Critical"}]
    new_alerts: List[dict] = []

    class Config:
        from_attributes = True


PHOTO_MAX_B64 = 420_000   # HIS-79: a 300 KB JPEG is ~400 KB base64; ciphertext adds a little
PHOTO_MIMES = ("image/jpeg", "image/webp")


class PhotoIn(BaseModel):
    """Plain photo (`data`) for a visible entry, ciphertext (`enc_data`) for a hidden one."""
    data: Optional[str] = None
    enc_data: Optional[str] = None
    mime: str = "image/jpeg"


class PhotoOut(BaseModel):
    txn_id: str
    mime: str
    data: Optional[str] = None
    enc_data: Optional[str] = None


class PreviewIn(TransactionCreate):
    """HIS-86: an entry as it would be saved. `replace_id` previews an edit of that entry."""
    replace_id: Optional[str] = None


class PreviewSide(BaseModel):
    formula_es: int
    forecast_es: int


class PreviewItem(BaseModel):
    id: str
    name: str
    before: dict
    after: dict


class PreviewOut(BaseModel):
    month_key: str
    before: PreviewSide
    after: PreviewSide
    items: List[PreviewItem] = []
