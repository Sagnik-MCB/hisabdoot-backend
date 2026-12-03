from sqlalchemy import Column, String, Integer, Boolean, ForeignKey, JSON, Text
from app.core.database import Base
from app.models.user import user_fk


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    type = Column(String, nullable=False)      # "income" | "expense" | "transfer"
    amt = Column(Integer, nullable=False)       # paise
    date = Column(String, nullable=False)       # YYYY-MM-DD
    time = Column(String, nullable=False, default="13:00")  # HH:MM
    cat = Column(String, ForeignKey("categories.id"), nullable=True)
    sub = Column(String, ForeignKey("subcategories.id"), nullable=True)
    acc = Column(String, ForeignKey("accounts.id"), nullable=False)
    to_acc = Column(String, ForeignKey("accounts.id"), nullable=True)   # for transfers
    item_id = Column(String, ForeignKey("plan_items.id"), nullable=True)
    note = Column(String, default="")
    tags = Column(JSON, default=list)           # list of strings
    hidden = Column(Boolean, default=False)
    oneoff = Column(Boolean, default=False)     # one-off purchase flag
    pre_plan = Column(Boolean, default=False)   # recorded before plan was saved
    rec_id = Column(String, ForeignKey("recurring_entries.id"), nullable=True)
    # HIS-18: client-side encrypted fields (base64, server never decrypts)
    enc_note = Column(Text, nullable=True)
    enc_photo = Column(Text, nullable=True)
