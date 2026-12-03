"""Per-user defaults and legacy-data claim."""
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import new_id
from app.models import OWNED_MODELS, Account, AppSettings, Category

# Exact order from the prototype (core.ts baseData); ids are now per-user uuids.
DEFAULT_CATEGORIES = [
    # ── expense (26) ─────────────────────────────
    ("Travel Official",   "✈️",  "expense"),
    ("Travel Unofficial", "🛺",  "expense"),
    ("Milk",              "🥛",  "expense"),
    ("Chira",             "🥣",  "expense"),
    ("Maa",               "❤️",  "expense"),
    ("Mobile Recharge",   "📱",  "expense"),
    ("Pocket FM",         "🎧",  "expense"),
    ("Google Subs",       "☁️",  "expense"),
    ("Jio Fiber",         "📶",  "expense"),
    ("Medicines",         "💊",  "expense"),
    ("Jio Saavan",        "🎵",  "expense"),
    ("Netflix",           "🎬",  "expense"),
    ("Blinkit",           "🛒",  "expense"),
    ("House Rent",        "🏠",  "expense"),
    ("Electric Bill",     "💡",  "expense"),
    ("Nogra Phela",       "🗑️",  "expense"),
    ("Jhee",              "🧹",  "expense"),
    ("Railways",          "🚆",  "expense"),
    ("Claude",            "🤖",  "expense"),
    ("Daily Exp.",        "🧾",  "expense"),
    ("Appliances Repair", "🔧",  "expense"),
    ("Shopping",          "🛍️",  "expense"),
    ("Extra Food",        "🍽️",  "expense"),
    ("Zoom",              "🎥",  "expense"),
    ("Star Health",       "🩺",  "expense"),
    ("LIC",               "🛡️",  "expense"),
    # ── income (2) ───────────────────────────────
    ("Salary",            "💼",  "income"),
    ("Others",            "➕",  "income"),
]

DEFAULT_ACCOUNTS = [
    ("Cash", "cash"),
    ("Bank", "bank"),
    ("UPI", "upi"),
    ("Credit card", "card"),
    ("Wallet", "wallet"),
]

# Serialises first-user detection across concurrent registrations.
CLAIM_LOCK_KEY = 72_310_001


def ensure_settings(db: Session, user_id: str) -> AppSettings:
    s = db.query(AppSettings).filter(AppSettings.user_id == user_id).first()
    if not s:
        s = AppSettings(id=new_id(), user_id=user_id, days={}, last_choice={})
        db.add(s)
        db.flush()
    return s


def seed_user_defaults(db: Session, user_id: str) -> None:
    order = {"expense": 0, "income": 0}
    for name, icon, kind in DEFAULT_CATEGORIES:
        db.add(Category(id=new_id(), user_id=user_id, name=name, icon=icon, kind=kind,
                        sort_order=order[kind]))
        order[kind] += 1
    for i, (name, atype) in enumerate(DEFAULT_ACCOUNTS):
        db.add(Account(id=new_id(), user_id=user_id, name=name, type=atype, opening=0,
                       sort_order=i, active=True))
    ensure_settings(db, user_id)
    db.flush()


def lock_registration(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CLAIM_LOCK_KEY})


def claim_legacy(db: Session, user_id: str) -> dict:
    """Give every ownerless row (pre-multi-user data) to `user_id`. Caller holds the lock."""
    counts = {}
    for model in OWNED_MODELS + [AppSettings]:
        table = model.__tablename__
        if model is AppSettings:
            # only one settings row per user: prefer the legacy 'main' row
            row = (db.query(AppSettings).filter(AppSettings.user_id.is_(None))
                   .order_by((AppSettings.id == "main").desc()).first())
            n = 0
            if row:
                row.user_id = user_id
                n = 1
            counts[table] = n
            continue
        counts[table] = (db.query(model).filter(model.user_id.is_(None))
                         .update({model.user_id: user_id}, synchronize_session=False))
    db.flush()
    return counts
