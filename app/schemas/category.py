from pydantic import BaseModel
from typing import Optional, List


class SubcategoryBase(BaseModel):
    name: str
    icon: str = "📦"


class SubcategoryCreate(SubcategoryBase):
    id: Optional[str] = None
    category_id: Optional[str] = None


class SubcategoryOut(SubcategoryBase):
    id: str
    category_id: str

    class Config:
        from_attributes = True


class CategoryBase(BaseModel):
    name: str
    icon: str = "📦"
    kind: str = "expense"


class CategoryCreate(CategoryBase):
    id: Optional[str] = None


class CategoryUpdate(BaseModel):
    kind: Optional[str] = None
    name: Optional[str] = None
    icon: Optional[str] = None


class CategoryOut(CategoryBase):
    id: str
    subs: List[SubcategoryOut] = []

    class Config:
        from_attributes = True
