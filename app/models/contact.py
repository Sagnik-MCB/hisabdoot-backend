from sqlalchemy import Column, String, Integer, ForeignKey
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.models.user import user_fk


class Contact(Base):
    __tablename__ = "contacts"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False)

    history = relationship("ShareHistory", back_populates="contact",
                           cascade="all, delete-orphan")


class ShareHistory(Base):
    __tablename__ = "share_history"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    contact_id = Column(String, ForeignKey("contacts.id"), nullable=False)
    date = Column(String, nullable=False)       # YYYY-MM-DD
    period = Column(String, nullable=False)     # human label "Nov 2026"
    pages = Column(Integer, default=6)
    # Checklist run 10 Dec 2026: orders shares made on the same day (newest first). ISO UTC
    # datetime; empty on rows saved before migration 0010.
    created_at = Column(String, nullable=True)

    contact = relationship("Contact", back_populates="history")
