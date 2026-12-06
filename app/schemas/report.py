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
    top: List[Any]
    # raw transactions for the table
    transactions: List[Any] = []
