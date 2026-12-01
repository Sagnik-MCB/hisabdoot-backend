from sqlalchemy import Column, String, Integer, Boolean, Enum
from app.core.database import Base
import enum


class AccountType(str, enum.Enum):
    bank = "bank"
    cash = "cash"
    upi = "UPI"
    card = "card"
    wallet = "wallet"


class Account(Base):
    __tablename__ = "accounts"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    type = Column(String, nullable=False, default="bank")  # AccountType values
    opening = Column(Integer, nullable=False, default=0)  # paise
    sort_order = Column(Integer, default=0)
    active = Column(Boolean, default=True)
