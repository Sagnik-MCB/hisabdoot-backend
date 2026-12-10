from datetime import date as _date
from typing import List, Literal, Optional

import re

from pydantic import BaseModel, Field, StrictInt, field_validator

TxType = Literal["income", "expense", "transfer"]

# HIS-22: amounts are whole paise above zero; ₹10 crore cap guards against typos and overflow.
MAX_AMT = 10_000_000_000
# Break testing 09 Dec 2026: ciphertext of a 500-character note fits easily; 5 MB did not belong here.
MAX_ENC = 4000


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
    # Break testing 09 Dec 2026: ASCII digits only (full-width "１２:００" showed as NaN in the app)
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", v):
        raise ValueError("time must be HH:MM")
    return v


MAX_TAGS_IN = 200


def _clean_tags(v: Optional[List[str]]) -> Optional[List[str]]:
    if v is None:
        return v
    # 3rd break test 10 Dec 2026: 20,000 tags took 37 s (quadratic). Now one pass that stops at 20.
    if len(v) > MAX_TAGS_IN:
        raise ValueError("too many tags")
    out: List[str] = []
    seen = set()
    for t in v:
        t = (t or "").strip()[:30]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
            if len(out) == 20:
                break
    return out


class TransactionCreate(BaseModel):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex
    type: TxType
    amt: StrictInt = Field(gt=0, le=MAX_AMT)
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
    enc_note: Optional[str] = Field(None, max_length=MAX_ENC)    # HIS-18: base64 ciphertext, server never decrypts
    enc_photo: Optional[str] = Field(None, max_length=MAX_ENC)

    _d = field_validator("date")(_check_date)
    _t = field_validator("time")(_check_time)
    _g = field_validator("tags")(_clean_tags)


class TransactionUpdate(BaseModel):
    type: Optional[TxType] = None
    amt: Optional[StrictInt] = Field(None, gt=0, le=MAX_AMT)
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
    enc_note: Optional[str] = Field(None, max_length=MAX_ENC)
    enc_photo: Optional[str] = Field(None, max_length=MAX_ENC)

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
    # Checklist run 10 Dec 2026: the entry is hidden because its plan item is (HD-05); the app
    # shows the Hidden tag for it too
    item_hidden: bool = False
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
    enc_name: Optional[str] = None
    before: dict
    after: dict


class PreviewOut(BaseModel):
    month_key: str
    before: PreviewSide
    after: PreviewSide
    items: List[PreviewItem] = []
