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
            default_cats = [
                ("travel_off","Travel Official","✈️","expense"),
                ("travel_un","Travel Unofficial","🛺","expense"),
                ("milk","Milk","🥛","expense"),
                ("food","Daily Exp.","🧾","expense"),
                ("blinkit","Blinkit","🛒","expense"),
                ("shopping","Shopping","🛍️","expense"),
                ("rent","House Rent","🏠","expense"),
                ("electric","Electric Bill","💡","expense"),
                ("medicines","Medicines","💊","expense"),
                ("mobile","Mobile & internet","📱","expense"),
                ("fiber","Jio Fiber","📶","expense"),
                ("saavn","Jio Saavan","🎵","expense"),
                ("netflix","Netflix","🎬","expense"),
                ("google","Google Subs","☁️","expense"),
                ("pocketfm","Pocket FM","🎧","expense"),
                ("repair","Appliances Repair","🔧","expense"),
                ("food_extra","Extra Food","🍽️","expense"),
                ("transport","Transport","🚆","expense"),
                ("star","Star Health","🩺","expense"),
                ("lic","LIC","🛡️","expense"),
                ("zoom","Zoom","🎥","expense"),
                ("claude_ai","Claude","🤖","expense"),
                ("maa","Maa","❤️","expense"),
                ("nogra","Nogra Phela","🗑️","expense"),
                ("jhee","Jhee","🧹","expense"),
                ("chira","Chira","🥣","expense"),
                ("salary","Salary","💼","income"),
                ("others","Others","➕","income"),
            ]
            for i, (cid, name, icon, kind) in enumerate(default_cats):
                db.add(Category(id=cid, name=name, icon=icon, kind=kind, sort_order=i))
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
