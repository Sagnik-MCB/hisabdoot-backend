from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import engine, Base
from app.api.v1.router import api_router

# Create all tables on startup (in production use Alembic migrations)
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Hisabdoot API",
    description="Personal finance tracker — Know your money. Stay in control.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/")
def root():
    return {"app": "Hisabdoot", "version": "0.1.0", "status": "ok"}


@app.on_event("startup")
async def seed_defaults():
    """Seed default categories and accounts if DB is empty."""
    from sqlalchemy.orm import Session
    from app.core.database import SessionLocal
    from app.models.category import Category
    from app.models.account import Account
    import uuid

    db: Session = SessionLocal()
    try:
        if db.query(Category).count() == 0:
            # Exact order and IDs from the prototype (core.ts baseData)
            default_cats = [
                # ── expense (26) ───────────────────────────────────────────
                ("travel_off", "Travel Official",   "✈️",  "expense",  0),
                ("travel_un",  "Travel Unofficial", "🛺",  "expense",  1),
                ("milk",       "Milk",              "🥛",  "expense",  2),
                ("chira",      "Chira",             "🥣",  "expense",  3),
                ("maa",        "Maa",               "❤️",  "expense",  4),
                ("mobile",     "Mobile Recharge",   "📱",  "expense",  5),
                ("pocketfm",   "Pocket FM",         "🎧",  "expense",  6),
                ("google",     "Google Subs",       "☁️",  "expense",  7),
                ("fiber",      "Jio Fiber",         "📶",  "expense",  8),
                ("medicines",  "Medicines",         "💊",  "expense",  9),
                ("saavn",      "Jio Saavan",        "🎵",  "expense", 10),
                ("netflix",    "Netflix",           "🎬",  "expense", 11),
                ("blinkit",    "Blinkit",           "🛒",  "expense", 12),
                ("rent",       "House Rent",        "🏠",  "expense", 13),
                ("electric",   "Electric Bill",     "💡",  "expense", 14),
                ("nogra",      "Nogra Phela",       "🗑️",  "expense", 15),
                ("jhee",       "Jhee",              "🧹",  "expense", 16),
                ("rail",       "Railways",          "🚆",  "expense", 17),
                ("claude",     "Claude",            "🤖",  "expense", 18),
                ("daily",      "Daily Exp.",        "🧾",  "expense", 19),
                ("repair",     "Appliances Repair", "🔧",  "expense", 20),
                ("shopping",   "Shopping",          "🛍️",  "expense", 21),
                ("food",       "Extra Food",        "🍽️",  "expense", 22),
                ("zoom",       "Zoom",              "🎥",  "expense", 23),
                ("star",       "Star Health",       "🩺",  "expense", 24),
                ("lic",        "LIC",               "🛡️",  "expense", 25),
                # ── income (2) ─────────────────────────────────────────────
                ("salary",     "Salary",            "💼",  "income",   0),
                ("others",     "Others",            "➕",  "income",   1),
            ]
            for cid, name, icon, kind, sort_order in default_cats:
                db.add(Category(id=cid, name=name, icon=icon, kind=kind, sort_order=sort_order))
        if db.query(Account).count() == 0:
            default_accounts = [
                ("bank","Bank","bank"),
                ("cash","Cash","cash"),
                ("upi","UPI","UPI"),
                ("card","Credit card","card"),
                ("wallet","Wallet","wallet"),
            ]
            for i, (aid, name, atype) in enumerate(default_accounts):
                db.add(Account(id=aid, name=name, type=atype, opening=0, sort_order=i))
        db.commit()
    finally:
        db.close()
