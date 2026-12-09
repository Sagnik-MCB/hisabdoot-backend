from sqlalchemy import BigInteger, Column, String, Integer, Boolean, ForeignKey, Index, JSON, Text
from app.core.database import Base
from app.models.user import user_fk


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    type = Column(String, nullable=False)      # "income" | "expense" | "transfer"
    amt = Column(BigInteger, nullable=False)       # paise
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
    enc_photo = Column(Text, nullable=True)   # unused: photos live in entry_photos (HIS-79)

    # HIS-97: month and item lookups with 20,000 entries
    __table_args__ = (
        Index("ix_transactions_user_date", "user_id", "date"),
        Index("ix_transactions_user_item_date", "user_id", "item_id", "date"),
    )


class TransactionTrash(Base):
    """HIS-26: a deleted transaction kept for Undo; restored with the same id.

    `data` holds every column of the deleted row. Rows older than a day are purged."""
    __tablename__ = "transaction_trash"

    id = Column(String, primary_key=True)          # the deleted transaction's id
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    data = Column(JSON, nullable=False)
    deleted_at = Column(String, nullable=False)     # ISO datetime (UTC)


class EntryPhoto(Base):
    """HIS-79: one bill photo per entry (decision 06 Dec 2026).

    The phone shrinks it to <= 1600 px JPEG under 300 KB and sends it base64. A hidden
    entry's photo arrives encrypted with the user key (`enc` true); the server never decrypts.
    `txn_id` has no foreign key on purpose: a deleted entry sits in the undo trash for a day
    and its photo must come back with it. The photo is removed when the trash is purged."""
    __tablename__ = "entry_photos"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    txn_id = Column(String, nullable=False, unique=True, index=True)
    mime = Column(String, nullable=False, default="image/jpeg")
    data = Column(Text, nullable=False)          # base64 image, or base64 ciphertext when enc
    enc = Column(Boolean, nullable=False, default=False)
    created_at = Column(String, nullable=False)  # ISO datetime (UTC)
