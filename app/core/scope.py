"""Per-user query scoping helpers.

Every lookup of user data goes through these, so a row owned by someone else is
indistinguishable from a missing row (404, never 403)."""
from typing import Optional, Type, TypeVar

from sqlalchemy.orm import Query, Session

from app.core.errors import ApiError

T = TypeVar("T")


def uid(user) -> str:
    return user if isinstance(user, str) else user.id


def q(db: Session, model: Type[T], user) -> Query:
    return db.query(model).filter(model.user_id == uid(user))


def lock_user(db: Session, user) -> None:
    """3rd break test 10 Dec 2026: serialize one user's check-then-write requests (unique names,
    limits, recurring posting). A no-op UPDATE of the user's row holds a row lock on Postgres
    and the write lock on SQLite until the request commits; other users are not blocked."""
    from sqlalchemy import update
    from app.models.user import User
    db.execute(update(User).where(User.id == uid(user)).values(id=User.id))


def too_many(db: Session, model, user, limit: int, *filters) -> None:
    if q(db, model, user).filter(*filters).count() >= limit:
        raise ApiError(422, "limit_reached", limit=limit)


def get_owned(db: Session, model: Type[T], obj_id: Optional[str], user, detail: str = "not_found") -> T:
    if not obj_id:
        raise ApiError(404, detail)
    obj = q(db, model, user).filter(model.id == obj_id).first()
    if obj is None:
        raise ApiError(404, detail)
    return obj


def check_refs(db: Session, user, **refs) -> None:
    """Validate that referenced ids belong to the user. Usage:
    check_refs(db, user, acc=body.acc, cat=body.cat, ...) ; None / "" values are skipped."""
    from app.models import (Account, Category, Contact, MonthlyPlan, PlanItem,
                            RecurringEntry, Subcategory)
    models = {
        "acc": Account, "to_acc": Account, "cat": Category, "sub": Subcategory,
        "item_id": PlanItem, "rec_id": RecurringEntry, "contact_id": Contact,
        "plan_id": MonthlyPlan, "category_id": Category,
    }
    for name, value in refs.items():
        if value in (None, ""):
            continue
        get_owned(db, models[name], value, user, detail=f"{name}_not_found")


def blank_to_none(v: Optional[str]) -> Optional[str]:
    return v if v not in ("",) else None
