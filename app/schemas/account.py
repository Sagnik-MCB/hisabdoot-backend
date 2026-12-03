from typing import Literal, Optional

from pydantic import BaseModel, Field

AccountTypeLit = Literal["cash", "bank", "upi", "card", "wallet"]


class AccountBase(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: AccountTypeLit = "bank"
    opening: int = Field(0, ge=0)


class AccountCreate(AccountBase):
    id: Optional[str] = None   # ignored: the server always generates uuid4().hex


class AccountUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    type: Optional[AccountTypeLit] = None
    opening: Optional[int] = Field(None, ge=0)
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
