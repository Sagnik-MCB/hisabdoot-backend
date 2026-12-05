from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

Kind = Literal["expense", "income"]


def _name(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = " ".join(v.split())
    if not v:
        raise ValueError("name is required")
    if len(v) > 40:
        raise ValueError("name is at most 40 characters")
    return v


def _icon(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip()
    if not v or len(v) > 16:  # one emoji, ZWJ sequences included
        raise ValueError("icon must be one emoji")
    return v


class SubcategoryCreate(BaseModel):
    id: Optional[str] = None           # ignored
    category_id: Optional[str] = None  # ignored: taken from the path
    name: str
    icon: str = "📦"
    _n = field_validator("name")(_name)
    _i = field_validator("icon")(_icon)


class SubcategoryUpdate(BaseModel):
    name: Optional[str] = None
    icon: Optional[str] = None
    _n = field_validator("name")(_name)
    _i = field_validator("icon")(_icon)


class SubcategoryOut(BaseModel):
    id: str
    category_id: str
    name: str
    icon: str = "📦"
    txn_count: int = 0     # visible entries only (HD-04: hidden ones are never counted out loud)
    in_use: bool = False   # any entry, hidden ones included

    class Config:
        from_attributes = True


class CategoryCreate(BaseModel):
    id: Optional[str] = None  # ignored
    name: str
    icon: str = "📦"
    kind: Kind = "expense"
    _n = field_validator("name")(_name)
    _i = field_validator("icon")(_icon)


class CategoryUpdate(BaseModel):
    kind: Optional[Kind] = None
    name: Optional[str] = None
    icon: Optional[str] = None
    _n = field_validator("name")(_name)
    _i = field_validator("icon")(_icon)


class CategoryOut(BaseModel):
    id: str
    name: str
    icon: str = "📦"
    kind: str = "expense"
    subs: List[SubcategoryOut] = []
    # HIS-21: usage, so the app can explain why a category cannot be deleted
    txn_count: int = 0     # visible transactions + recurring entries in the category or its subs
    in_use: bool = False   # any entry, hidden ones included (blocks delete)
    sub_count: int = 0

    class Config:
        from_attributes = True
