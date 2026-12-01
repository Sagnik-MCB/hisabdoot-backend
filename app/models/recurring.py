from sqlalchemy import Column, String, Integer, Boolean, ForeignKey
from app.core.database import Base


class RecurringEntry(Base):
    __tablename__ = "recurring_entries"

    id = Column(String, primary_key=True)
    type = Column(String, nullable=False)       # income|expense
    name = Column(String, nullable=False)
    amt = Column(Integer, nullable=False)       # paise
    freq = Column(String, nullable=False)       # daily|weekly|monthly|quarterly|halfyearly|yearly
    start = Column(String, nullable=False)      # YYYY-MM-DD
    last = Column(String, default="")           # last posted date
    cat = Column(String, ForeignKey("categories.id"), nullable=False)
    acc = Column(String, ForeignKey("accounts.id"), nullable=False)
    item_name = Column(String, default="")     # estimate item name to link to
    hidden = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
