from pydantic import BaseModel
from typing import Optional


class AccountBase(BaseModel):
    name: str
    type: str = "bank"
    opening: int = 0


class AccountCreate(AccountBase):
    id: Optional[str] = None


class AccountUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    opening: Optional[int] = None


class AccountOut(AccountBase):
    id: str
    balance: int = 0  # computed

    class Config:
        from_attributes = True
