from sqlalchemy import Column, String, Integer, Boolean, ForeignKey
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.models.user import user_fk


class Category(Base):
    __tablename__ = "categories"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    name = Column(String, nullable=False)
    icon = Column(String, nullable=False, default="📦")
    kind = Column(String, nullable=False)  # "expense" | "income"
    sort_order = Column(Integer, default=0)

    subs = relationship("Subcategory", back_populates="category",
                        cascade="all, delete-orphan", order_by="Subcategory.sort_order")


class Subcategory(Base):
    __tablename__ = "subcategories"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    category_id = Column(String, ForeignKey("categories.id"), nullable=False)
    name = Column(String, nullable=False)
    icon = Column(String, nullable=False, default="📦")
    sort_order = Column(Integer, default=0)

    category = relationship("Category", back_populates="subs")
