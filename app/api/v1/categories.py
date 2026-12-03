import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload
from typing import List

from app.core.database import get_db
from app.models.category import Category, Subcategory
from app.schemas.category import (CategoryCreate, CategoryUpdate, CategoryOut,
                                   SubcategoryCreate, SubcategoryOut)

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("", response_model=List[CategoryOut])
def list_categories(db: Session = Depends(get_db)):
    return db.query(Category).options(selectinload(Category.subs)).order_by(Category.sort_order).all()


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryCreate, db: Session = Depends(get_db)):
    c = Category(id=body.id or str(uuid.uuid4())[:8],
                 name=body.name, icon=body.icon, kind=body.kind)
    db.add(c); db.commit(); db.refresh(c)
    return c


@router.put("/{cat_id}", response_model=CategoryOut)
def update_category(cat_id: str, body: CategoryUpdate, db: Session = Depends(get_db)):
    c = db.query(Category).filter(Category.id == cat_id).first()
    if not c:
        raise HTTPException(404)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return c


@router.delete("/{cat_id}", status_code=204)
def delete_category(cat_id: str, db: Session = Depends(get_db)):
    from app.models.transaction import Transaction
    from app.models.recurring import RecurringEntry
    n = db.query(Transaction).filter(Transaction.cat == cat_id).count()
    m = db.query(RecurringEntry).filter(RecurringEntry.cat == cat_id).count()
    if n or m:
        raise HTTPException(400, detail=f"Cannot delete: {n} transactions and {m} recurring entries use this category")
    c = db.query(Category).filter(Category.id == cat_id).first()
    if not c:
        raise HTTPException(404)
    db.delete(c); db.commit()


# ── subcategories ─────────────────────────────────────────────────────────────

@router.post("/{cat_id}/subs", response_model=SubcategoryOut, status_code=201)
def create_subcategory(cat_id: str, body: SubcategoryCreate, db: Session = Depends(get_db)):
    c = db.query(Category).filter(Category.id == cat_id).first()
    if not c:
        raise HTTPException(404)
    s = Subcategory(id=body.id or str(uuid.uuid4())[:8],
                    category_id=cat_id, name=body.name, icon=body.icon)
    db.add(s); db.commit(); db.refresh(s)
    return s


@router.put("/{cat_id}/subs/{sub_id}", response_model=SubcategoryOut)
def update_subcategory(cat_id: str, sub_id: str,
                       body: SubcategoryCreate, db: Session = Depends(get_db)):
    s = db.query(Subcategory).filter(Subcategory.id == sub_id,
                                      Subcategory.category_id == cat_id).first()
    if not s:
        raise HTTPException(404)
    if body.name:
        s.name = body.name
    if body.icon:
        s.icon = body.icon
    db.commit(); db.refresh(s)
    return s


@router.delete("/{cat_id}/subs/{sub_id}", status_code=204)
def delete_subcategory(cat_id: str, sub_id: str, db: Session = Depends(get_db)):
    from app.models.transaction import Transaction
    n = db.query(Transaction).filter(Transaction.sub == sub_id).count()
    if n:
        raise HTTPException(400, detail=f"Cannot delete: {n} transactions use this subcategory")
    s = db.query(Subcategory).filter(Subcategory.id == sub_id).first()
    if not s:
        raise HTTPException(404)
    db.delete(s); db.commit()
