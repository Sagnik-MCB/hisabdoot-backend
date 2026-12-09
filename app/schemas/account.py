from typing import Literal, Optional

from pydantic import BaseModel, Field, StrictInt, field_validator

from app.schemas.plan import MAX_BALANCE

AccountTypeLit = Literal["cash", "bank", "upi", "card", "wallet"]


def _acc_name(v):
    """Break testing 09 Dec 2026: a blank name or control characters made an account no one can read."""
    if v is None:
        return v
    v = "".join(ch for ch in v if ch.isprintable()).strip()
    if not v:
        raise ValueError("name is required")
    return v


class AccountBase(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: AccountTypeLit = "bank"
    opening: StrictInt = Field(0, ge=0, le=MAX_BALANCE)
    _n = field_validator("name")(_acc_name)


class AccountCreate(AccountBase):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex


class AccountUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    type: Optional[AccountTypeLit] = None
    opening: Optional[StrictInt] = Field(None, ge=0, le=MAX_BALANCE)
    _n = field_validator("name")(_acc_name)
    active: Optional[bool] = None
    sort_order: Optional[int] = None


class AccountOut(BaseModel):
    id: str
    name: str
    type: str
    opening: int
    active: bool = True
    sort_order: int = 0
    balance: int = 0  # computed

    class Config:
        from_attributes = True
