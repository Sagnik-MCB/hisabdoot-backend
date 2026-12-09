from sqlalchemy import BigInteger, Column, String, Integer, Boolean, ForeignKey
from app.core.database import Base
from app.models.user import user_fk


class RecurringEntry(Base):
    __tablename__ = "recurring_entries"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    type = Column(String, nullable=False)       # income|expense
    name = Column(String, nullable=False)
    amt = Column(BigInteger, nullable=False)       # paise
    freq = Column(String, nullable=False)       # daily|weekly|monthly|quarterly|halfyearly|yearly
    start = Column(String, nullable=False)      # YYYY-MM-DD
    last = Column(String, default="")           # last posted date
    # past due dates whose month has no plan yet, comma separated; posted once it has one
    skipped = Column(String, nullable=False, default="", server_default="")
    cat = Column(String, ForeignKey("categories.id"), nullable=False)
    acc = Column(String, ForeignKey("accounts.id"), nullable=False)
    item_name = Column(String, default="")     # estimate item name to link to
    hidden = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
