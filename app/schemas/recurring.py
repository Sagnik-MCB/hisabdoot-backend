from pydantic import BaseModel
from typing import Optional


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
    last: str = ""


class RecurringUpdate(BaseModel):
    type: Optional[str] = None
    name: Optional[str] = None
    amt: Optional[int] = None
    freq: Optional[str] = None
    start: Optional[str] = None
    cat: Optional[str] = None
    acc: Optional[str] = None
    item_name: Optional[str] = None
    hidden: Optional[bool] = None
    active: Optional[bool] = None
    last: Optional[str] = None


class RecurringOut(RecurringBase):
    id: str
    last: str
    next_due: Optional[str] = None

    class Config:
        from_attributes = True
