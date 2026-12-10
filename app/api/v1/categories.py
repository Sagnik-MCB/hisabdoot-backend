"""HIS-21 (EN-04): categories and subcategories with custom names and icons.

Delete rule (client decision 30 Nov / 05 Dec 2026): a category can be deleted only when it
has no entries (transactions or recurring entries) and no subcategories."""
from collections import Counter
from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.core.scope import get_owned, lock_user, q, too_many
from app.core.security import new_id
from app.models.category import Category, Subcategory
from app.models.recurring import RecurringEntry
from app.services.recurring_cleanup import drop_recurring
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.category import (CategoryCreate, CategoryOut, CategoryUpdate,
                                  SubcategoryCreate, SubcategoryOut, SubcategoryUpdate)
from app.services.calc import hidden_item_ids

router = APIRouter(prefix="/categories", tags=["categories"])

# 3rd break test 10 Dec 2026: no list grows without end
MAX_CATEGORIES = 200      # income + expense
MAX_SUBS = 100            # per category


# ── usage ─────────────────────────────────────────────────────────────────────

class Usage:
    """Entry counts per category / subcategory: `all` includes hidden entries (delete rule),
    `visible` does not (HD-04: the app never reveals how many hidden entries exist)."""

    def __init__(self, db: Session, user: User):
        hid_items = hidden_item_ids(db, user.id)
        rows = q(db, Transaction, user).with_entities(
            Transaction.cat, Transaction.sub, Transaction.hidden, Transaction.item_id).all()
        self.cat_all, self.cat_vis = Counter(), Counter()
        self.sub_all, self.sub_vis = Counter(), Counter()
        for cat, sub, hidden, item_id in rows:
            vis = not hidden and item_id not in hid_items
            if cat:
                self.cat_all[cat] += 1
                self.cat_vis[cat] += vis
            if sub:
                self.sub_all[sub] += 1
                self.sub_vis[sub] += vis
        # Recurring entries were removed from the app (phone testing 07 Dec 2026): old ones
        # no longer keep a category in use; they are dropped with the category.


def _sub_out(s: Subcategory, u: Usage) -> SubcategoryOut:
    return SubcategoryOut(id=s.id, category_id=s.category_id, name=s.name, icon=s.icon,
                          txn_count=u.sub_vis[s.id], in_use=u.sub_all[s.id] > 0)


def _cat_out(c: Category, u: Usage) -> CategoryOut:
    # transactions carry both cat and sub, so the category count already covers its subs
    return CategoryOut(id=c.id, name=c.name, icon=c.icon, kind=c.kind,
                       subs=[_sub_out(s, u) for s in c.subs],
                       txn_count=u.cat_vis[c.id], in_use=u.cat_all[c.id] > 0,
                       sub_count=len(c.subs))


def _name_taken(db: Session, user: User, kind: str, name: str, exclude: str = None) -> bool:
    qq = q(db, Category, user).filter(Category.kind == kind,
                                      func.lower(Category.name) == name.lower())
    if exclude:
        qq = qq.filter(Category.id != exclude)
    return db.query(qq.exists()).scalar()


def _sub_name_taken(db: Session, user: User, cat_id: str, name: str, exclude: str = None) -> bool:
    qq = q(db, Subcategory, user).filter(Subcategory.category_id == cat_id,
                                         func.lower(Subcategory.name) == name.lower())
    if exclude:
        qq = qq.filter(Subcategory.id != exclude)
    return db.query(qq.exists()).scalar()


# ── categories ────────────────────────────────────────────────────────────────

@router.get("", response_model=List[CategoryOut])
def list_categories(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    u = Usage(db, user)
    return [_cat_out(c, u) for c in q(db, Category, user).order_by(Category.sort_order).all()]


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryCreate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    lock_user(db, user)
    too_many(db, Category, user, MAX_CATEGORIES)
    if _name_taken(db, user, body.kind, body.name):
        raise ApiError(409, "category_name_taken")
    n = q(db, Category, user).filter(Category.kind == body.kind).count()
    c = Category(id=new_id(), user_id=user.id, name=body.name, icon=body.icon,
                 kind=body.kind, sort_order=n)
    db.add(c); db.commit(); db.refresh(c)
    return _cat_out(c, Usage(db, user))


@router.put("/{cat_id}", response_model=CategoryOut)
@router.patch("/{cat_id}", response_model=CategoryOut)
def update_category(cat_id: str, body: CategoryUpdate, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    lock_user(db, user)
    c = get_owned(db, Category, cat_id, user)
    u = Usage(db, user)
    data = body.model_dump(exclude_none=True)
    kind = data.get("kind", c.kind)
    if kind != c.kind and u.cat_all[c.id]:
        raise ApiError(409, "category_in_use")  # entries would no longer match their type
    if _name_taken(db, user, kind, data.get("name", c.name), exclude=c.id):
        raise ApiError(409, "category_name_taken")
    for k, v in data.items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return _cat_out(c, u)


@router.delete("/{cat_id}", status_code=204)
def delete_category(cat_id: str, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    c = get_owned(db, Category, cat_id, user)
    if c.subs:
        raise ApiError(409, "category_has_subs", subs=len(c.subs))
    u = Usage(db, user)
    if u.cat_all[c.id]:
        raise ApiError(409, "category_in_use", entries=u.cat_vis[c.id])
    drop_recurring(db, user, RecurringEntry.cat == c.id)
    db.delete(c); db.commit()


# ── subcategories ─────────────────────────────────────────────────────────────

@router.post("/{cat_id}/subs", response_model=SubcategoryOut, status_code=201)
def create_subcategory(cat_id: str, body: SubcategoryCreate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    lock_user(db, user)
    c = get_owned(db, Category, cat_id, user)
    too_many(db, Subcategory, user, MAX_SUBS, Subcategory.category_id == c.id)
    if _sub_name_taken(db, user, c.id, body.name):
        raise ApiError(409, "subcategory_name_taken")
    s = Subcategory(id=new_id(), user_id=user.id, category_id=c.id, name=body.name,
                    icon=body.icon, sort_order=len(c.subs))
    db.add(s); db.commit(); db.refresh(s)
    return _sub_out(s, Usage(db, user))


def _owned_sub(db: Session, user: User, cat_id: str, sub_id: str) -> Subcategory:
    s = q(db, Subcategory, user).filter(Subcategory.id == sub_id,
                                       Subcategory.category_id == cat_id).first()
    if not s:
        raise ApiError(404, "not_found")
    return s


@router.put("/{cat_id}/subs/{sub_id}", response_model=SubcategoryOut)
@router.patch("/{cat_id}/subs/{sub_id}", response_model=SubcategoryOut)
def update_subcategory(cat_id: str, sub_id: str, body: SubcategoryUpdate,
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    lock_user(db, user)
    s = _owned_sub(db, user, cat_id, sub_id)
    if body.name and _sub_name_taken(db, user, cat_id, body.name, exclude=s.id):
        raise ApiError(409, "subcategory_name_taken")
    if body.name:
        s.name = body.name
    if body.icon:
        s.icon = body.icon
    db.commit(); db.refresh(s)
    return _sub_out(s, Usage(db, user))


@router.delete("/{cat_id}/subs/{sub_id}", status_code=204)
def delete_subcategory(cat_id: str, sub_id: str, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    s = _owned_sub(db, user, cat_id, sub_id)
    u = Usage(db, user)
    if u.sub_all[s.id]:
        raise ApiError(409, "subcategory_in_use", entries=u.sub_vis[s.id])
    db.delete(s); db.commit()
