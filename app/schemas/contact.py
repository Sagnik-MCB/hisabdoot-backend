from pydantic import BaseModel
from typing import Optional, List


class ShareHistoryOut(BaseModel):
    id: str
    date: str
    period: str
    pages: int

    class Config:
        from_attributes = True


class ContactBase(BaseModel):
    name: str
    phone: str


class ContactCreate(ContactBase):
    id: Optional[str] = None


class ContactUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None


class ContactOut(ContactBase):
    id: str
    history: List[ShareHistoryOut] = []

    class Config:
        from_attributes = True
