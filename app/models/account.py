from sqlalchemy import BigInteger, Column, String, Integer, Boolean, Enum
from app.core.database import Base
from app.models.user import user_fk
import enum


class AccountType(str, enum.Enum):
    cash = "cash"
    bank = "bank"
    upi = "upi"
    card = "card"
    wallet = "wallet"


ACCOUNT_TYPES = tuple(t.value for t in AccountType)


class Account(Base):
    __tablename__ = "accounts"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    name = Column(String, nullable=False)
    type = Column(String, nullable=False, default="bank")  # cash|bank|upi|card|wallet
    opening = Column(BigInteger, nullable=False, default=0)  # paise
    sort_order = Column(Integer, default=0)
    active = Column(Boolean, default=True)
