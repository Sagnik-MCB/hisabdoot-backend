import json, base64, os
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from app.core.database import get_db
from app.models.settings import AppSettings
from app.services.calc import today_str

router = APIRouter(prefix="/backup", tags=["backup"])


def _settings(db: Session) -> AppSettings:
    s = db.query(AppSettings).filter(AppSettings.id == "main").first()
    if not s:
        s = AppSettings(id="main"); db.add(s); db.commit(); db.refresh(s)
    return s


@router.post("/export")
def export_backup(db: Session = Depends(get_db)):
    """
    Export all data as a JSON blob (encrypted in production via AES-GCM on client).
    For the API version we return plain JSON the client should encrypt before storing.
    """
    from app.models.account import Account
    from app.models.category import Category, Subcategory
    from app.models.transaction import Transaction
    from app.models.plan import MonthlyPlan, PlanItem, PlanChange, ExceededRecord, Alert
    from app.models.recurring import RecurringEntry
    from app.models.contact import Contact, ShareHistory

    def to_dict(row):
        return {c.name: getattr(row, c.name)
                for c in row.__table__.columns}

    data = {
        "accounts": [to_dict(r) for r in db.query(Account).all()],
        "categories": [to_dict(r) for r in db.query(Category).all()],
        "subcategories": [to_dict(r) for r in db.query(Subcategory).all()],
        "transactions": [to_dict(r) for r in db.query(Transaction).all()],
        "plans": [to_dict(r) for r in db.query(MonthlyPlan).all()],
        "plan_items": [to_dict(r) for r in db.query(PlanItem).all()],
        "plan_changes": [to_dict(r) for r in db.query(PlanChange).all()],
        "exceeded": [to_dict(r) for r in db.query(ExceededRecord).all()],
        "alerts": [to_dict(r) for r in db.query(Alert).all()],
        "recurring": [to_dict(r) for r in db.query(RecurringEntry).all()],
        "contacts": [to_dict(r) for r in db.query(Contact).all()],
        "share_history": [to_dict(r) for r in db.query(ShareHistory).all()],
        "settings": to_dict(_settings(db)),
        "exported_at": today_str(),
    }
    s = _settings(db)
    s.backup_last_at = today_str()
    s.backup_last_kind = "Manual"
    db.commit()
    return data


@router.post("/import")
def import_backup(data: dict, db: Session = Depends(get_db)):
    """
    Restore from exported backup JSON. Wipes all existing data.
    """
    from app.models.account import Account
    from app.models.category import Category, Subcategory
    from app.models.transaction import Transaction
    from app.models.plan import MonthlyPlan, PlanItem, PlanChange, ExceededRecord, Alert
    from app.models.recurring import RecurringEntry
    from app.models.contact import Contact, ShareHistory

    # Clear tables in dependency order
    for model in [Alert, ExceededRecord, PlanChange, PlanItem, MonthlyPlan,
                  Transaction, ShareHistory, Contact, RecurringEntry,
                  Subcategory, Category, Account]:
        db.query(model).delete()
    db.commit()

    def insert_rows(model, rows):
        for row in (rows or []):
            db.add(model(**row))
        db.commit()

    insert_rows(Account, data.get("accounts"))
    insert_rows(Category, data.get("categories"))
    insert_rows(Subcategory, data.get("subcategories"))
    insert_rows(RecurringEntry, data.get("recurring"))
    insert_rows(Contact, data.get("contacts"))
    insert_rows(ShareHistory, data.get("share_history"))
    insert_rows(MonthlyPlan, data.get("plans"))
    insert_rows(PlanItem, data.get("plan_items"))
    insert_rows(PlanChange, data.get("plan_changes"))
    insert_rows(ExceededRecord, data.get("exceeded"))
    insert_rows(Alert, data.get("alerts"))

    if "settings" in data:
        s_data = data["settings"]
        s = _settings(db)
        for k, v in s_data.items():
            if hasattr(s, k) and k != "id":
                setattr(s, k, v)
        db.commit()

    return {"imported": True, "exported_at": data.get("exported_at")}
