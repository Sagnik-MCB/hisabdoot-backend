from datetime import date as _date
from typing import Literal, Optional

from pydantic import BaseModel, Field, StrictInt, field_validator

from app.schemas.transaction import MAX_AMT

# Break testing 09 Dec 2026: -500, 0, "bogus", "hourly" or "not-a-date" were saved, and then
# posting due entries failed with a 500. Rules apply to what comes in; output stays loose so
# rows saved before this still load.
RecType = Literal["income", "expense"]
Freq = Literal["daily", "weekly", "monthly", "quarterly", "halfyearly", "yearly"]


def _rec_date(v: Optional[str]) -> Optional[str]:
    if v is None or v == "":
        return v
    try:
        d = _date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValueError("date must be YYYY-MM-DD")
    # 2nd break test 09 Dec 2026: "9999-12-31" made working out the next date fail (500)
    if len(v) != 10 or not 2000 <= d.year <= 2100:
        raise ValueError("date must be YYYY-MM-DD between 2000 and 2100")
    return v


def _rec_name(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip()
    if not v:
        raise ValueError("name is required")
    return v


class RecurringBase(BaseModel):
    type: str
    name: str
    amt: int
    freq: str = "monthly"
    start: str
    cat: str
    acc: str
    item_name: str = ""
    hidden: bool = False
    active: bool = True


class RecurringCreate(RecurringBase):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex
    type: RecType
    name: str = Field(max_length=60)
    amt: StrictInt = Field(gt=0, le=MAX_AMT)
    freq: Freq = "monthly"
    last: str = ""

    _s = field_validator("start", "last")(_rec_date)
    _n = field_validator("name")(_rec_name)


class RecurringUpdate(BaseModel):
    type: Optional[RecType] = None
    name: Optional[str] = Field(None, max_length=60)
    amt: Optional[StrictInt] = Field(None, gt=0, le=MAX_AMT)
    freq: Optional[Freq] = None
    start: Optional[str] = None
    cat: Optional[str] = None
    acc: Optional[str] = None
    item_name: Optional[str] = None
    hidden: Optional[bool] = None
    active: Optional[bool] = None
    last: Optional[str] = None

    _s = field_validator("start", "last")(_rec_date)
    _n = field_validator("name")(_rec_name)


class RecurringOut(RecurringBase):
    id: str
    last: str
    next_due: Optional[str] = None

    class Config:
        from_attributes = True
