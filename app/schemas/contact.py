from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class ShareHistoryOut(BaseModel):
    id: str
    date: str
    period: str
    pages: int
    created_at: Optional[str] = None
    # CT-06: WhatsApp does not report delivery, so every share is "started"
    status: Literal["started"] = "started"

    class Config:
        from_attributes = True


def _name(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip()
    if not 1 <= len(v) <= 80:
        raise ValueError("name must be 1-80 characters")
    return v


class ContactCreate(BaseModel):
    name: str
    phone: str = Field(max_length=40)   # normalised in the endpoint (422 invalid_phone)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        return _name(v)


class ContactUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = Field(default=None, max_length=40)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        return _name(v)


class ShareIn(BaseModel):
    """HIS-76: share to a saved contact (contact_id) or to a picked / typed one (name + phone),
    which is saved if it is not listed yet."""
    contact_id: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = Field(default=None, max_length=40)
    period: str = Field(min_length=1, max_length=60)
    pages: int = Field(default=6, ge=1, le=6)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        return _name(v)


class ContactOut(BaseModel):
    id: str
    name: str
    phone: str
    history: List[ShareHistoryOut] = []

    class Config:
        from_attributes = True
