from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.core.scope import get_owned, q
from app.core.security import new_id
from app.models.category import Category, Subcategory
from app.models.recurring import RecurringEntry
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.category import (CategoryCreate, CategoryOut, CategoryUpdate,
                                  SubcategoryCreate, SubcategoryOut)

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("", response_model=List[CategoryOut])
def list_categories(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return q(db, Category, user).order_by(Category.sort_order).all()


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryCreate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    n = q(db, Category, user).filter(Category.kind == body.kind).count()
    c = Category(id=new_id(), user_id=user.id, name=body.name, icon=body.icon,
                 kind=body.kind, sort_order=n)
    db.add(c); db.commit(); db.refresh(c)
    return c


@router.put("/{cat_id}", response_model=CategoryOut)
def update_category(cat_id: str, body: CategoryUpdate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    c = get_owned(db, Category, cat_id, user)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return c


@router.delete("/{cat_id}", status_code=204)
def delete_category(cat_id: str, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    c = get_owned(db, Category, cat_id, user)
    n = q(db, Transaction, user).filter(Transaction.cat == cat_id).count()
    m = q(db, RecurringEntry, user).filter(RecurringEntry.cat == cat_id).count()
    if n or m:
        raise ApiError(400, f"Cannot delete: {n} transactions and {m} recurring entries use this category")
    sub_ids = [s.id for s in c.subs]
    if sub_ids and q(db, Transaction, user).filter(Transaction.sub.in_(sub_ids)).count():
        raise ApiError(400, "Cannot delete: transactions use a subcategory of this category")
    db.delete(c); db.commit()


# ── subcategories ─────────────────────────────────────────────────────────────

@router.post("/{cat_id}/subs", response_model=SubcategoryOut, status_code=201)
def create_subcategory(cat_id: str, body: SubcategoryCreate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    c = get_owned(db, Category, cat_id, user)
    s = Subcategory(id=new_id(), user_id=user.id, category_id=c.id, name=body.name,
                    icon=body.icon, sort_order=len(c.subs))
    db.add(s); db.commit(); db.refresh(s)
    return s


def _owned_sub(db: Session, user: User, cat_id: str, sub_id: str) -> Subcategory:
    s = q(db, Subcategory, user).filter(Subcategory.id == sub_id,
                                       Subcategory.category_id == cat_id).first()
    if not s:
        raise ApiError(404, "not_found")
    return s


@router.put("/{cat_id}/subs/{sub_id}", response_model=SubcategoryOut)
def update_subcategory(cat_id: str, sub_id: str, body: SubcategoryCreate,
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = _owned_sub(db, user, cat_id, sub_id)
    if body.name:
        s.name = body.name
    if body.icon:
        s.icon = body.icon
    db.commit(); db.refresh(s)
    return s


@router.delete("/{cat_id}/subs/{sub_id}", status_code=204)
def delete_subcategory(cat_id: str, sub_id: str, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    s = _owned_sub(db, user, cat_id, sub_id)
    n = q(db, Transaction, user).filter(Transaction.sub == sub_id).count()
    if n:
        raise ApiError(400, f"Cannot delete: {n} transactions use this subcategory")
    db.delete(s); db.commit()
