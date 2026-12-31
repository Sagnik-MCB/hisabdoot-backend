from datetime import date as _date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

MAX_REVEALED = 2000      # hidden names / notes per request
MAX_REVEALED_LEN = 200


class ReportPeriod(BaseModel):
    kind: Literal["day", "week", "month", "fy", "custom"] = "month"
    date: Optional[str] = None
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    inc_hidden: bool = False
    # HIS-71: decrypted on the phone, only with inc_hidden; used for this response only
    names: Dict[str, str] = Field(default_factory=dict)     # plan item id -> name
    notes: Dict[str, str] = Field(default_factory=dict)     # transaction id -> note
    # HIS-94 (RP-06): one category, account and/or tag; applies to the screen and the file
    cat: Optional[str] = Field(None, max_length=64)
    acc: Optional[str] = Field(None, max_length=64)
    tag: Optional[str] = Field(None, max_length=30)
    # 31 Dec 2026: one estimate: its item ids (the same name in each month, comma-separated),
    # or "none" for Unplanned entries
    item: Optional[str] = Field(None, max_length=4000)

    @field_validator("cat", "acc", "tag", "item")
    @classmethod
    def _blank_none(cls, v: Optional[str]) -> Optional[str]:
        return (v or "").strip() or None

    @field_validator("date", "from_date", "to_date")
    @classmethod
    def _iso(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        try:
            if _date.fromisoformat(v).isoformat() != v:
                raise ValueError
        except ValueError:
            raise ValueError("date must be YYYY-MM-DD")
        return v

    @field_validator("names", "notes")
    @classmethod
    def _limits(cls, v: Dict[str, str]) -> Dict[str, str]:
        if len(v) > MAX_REVEALED or any(len(k) > 64 or len(x) > MAX_REVEALED_LEN for k, x in v.items()):
            raise ValueError("too many or too long")
        return v


class HiddenRef(BaseModel):
    id: str
    enc: str


class HiddenRefsOut(BaseModel):
    items: List[HiddenRef]       # hidden plan items: enc_name
    notes: List[HiddenRef]       # hidden entries (or entries of hidden items): enc_note


class ChartRow(BaseModel):
    k: str
    v: List[int]
    c: Optional[str] = None
    m: Optional[int] = None
    # HIS-93 (RP-05): what a tap on this part opens in Entries
    id: Optional[str] = None      # category / account id
    a: Optional[str] = None       # first date of the bar or point
    b: Optional[str] = None       # last date


class ReportData(BaseModel):
    label: str
    from_date: str
    to_date: str
    inc: int
    exp: int
    bal: int
    rate: Optional[int]
    omitted: bool
    es: Optional[int]
    es_mk: Optional[str]
    # chart data
    ive: List[ChartRow]
    daily: List[ChartRow]
    trend: List[ChartRow]
    cats: List[ChartRow]
    sources: List[ChartRow]
    budget: List[ChartRow]
    accts: List[ChartRow]
    exceeded: List[Any]
    top: List[Any]                # 31 Dec 2026: every expense of the period, largest first
    # 31 Dec 2026: spending per estimate (Unplanned last), and the estimate filter's choices
    items: List[ChartRow] = []
    estimates: List[Any] = []     # [{k: name, id: "id1,id2" | "none"}]
    # raw transactions for the table
    transactions: List[Any] = []
    # HIS-94: e.g. "Food · Cash · #office"; empty when nothing is filtered
    filter_label: str = ""
    # HIS-108 (RP-07)
    calendar: List[Any] = []      # [{d: date, v: expense}] for days with spending
    yoy: Optional[Any] = None     # same period last year
    unusual: List[Any] = []       # decision 06 Dec 2026
