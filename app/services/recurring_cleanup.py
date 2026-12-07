"""Recurring entries were removed from the app (phone testing 07 Dec 2026). The table and API
stay for old data and backups; rows left over must not block deleting an account or category."""
from sqlalchemy.orm import Session

from app.core.scope import q
from app.models.recurring import RecurringEntry
from app.models.transaction import Transaction
from app.models.user import User


def drop_recurring(db: Session, user: User, cond) -> None:
    ids = [r.id for r in q(db, RecurringEntry, user).filter(cond).all()]
    if not ids:
        return
    q(db, Transaction, user).filter(Transaction.rec_id.in_(ids)).update(
        {Transaction.rec_id: None}, synchronize_session=False)
    q(db, RecurringEntry, user).filter(RecurringEntry.id.in_(ids)).delete(synchronize_session=False)
    db.flush()
