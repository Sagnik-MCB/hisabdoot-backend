from sqlalchemy import BigInteger, Column, String, Integer, Boolean, ForeignKey, JSON, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.models.user import user_fk


class MonthlyPlan(Base):
    __tablename__ = "monthly_plans"
    __table_args__ = (UniqueConstraint("user_id", "month_key", name="uq_monthly_plans_user_month"),)

    id = Column(String, primary_key=True)
    user_id = user_fk()
    month_key = Column(String, nullable=False)  # "YYYY-MM", unique per user
    M = Column(BigInteger, nullable=False)   # money in hand, paise (current, may be corrected)
    M0 = Column(BigInteger, nullable=True)   # money in hand when the plan was saved (HIS-30)
    saved_at = Column(String, nullable=False)  # ISO date string
    closed_date = Column(String, nullable=True)
    closed_start_es = Column(BigInteger, nullable=True)
    closed_end_es = Column(BigInteger, nullable=True)
    closed_estimates = Column(BigInteger, nullable=True)
    closed_actual = Column(BigInteger, nullable=True)

    items = relationship("PlanItem", back_populates="plan",
                         cascade="all, delete-orphan", order_by="PlanItem.sort_order")
    changes = relationship("PlanChange", back_populates="plan",
                           cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="plan",
                          cascade="all, delete-orphan")
    exceeded = relationship("ExceededRecord", back_populates="plan",
                            cascade="all, delete-orphan")


class PlanItem(Base):
    __tablename__ = "plan_items"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    name = Column(String, nullable=False)
    E = Column(BigInteger, nullable=False)         # estimate, paise
    plan_e = Column(BigInteger, nullable=True)     # estimate at plan creation
    type = Column(String, nullable=False, default="daily")  # daily|fixed|occasional
    due = Column(Integer, nullable=True)        # day of month for fixed
    done = Column(Boolean, default=False)
    done_date = Column(String, nullable=True)
    hidden = Column(Boolean, default=False)
    removed = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)
    alerted = Column(JSON, default=dict)        # {itemId:status -> 1}
    # HIS-18: client-side encrypted fields (base64, server never decrypts)
    enc_name = Column(Text, nullable=True)
    enc_note = Column(Text, nullable=True)

    plan = relationship("MonthlyPlan", back_populates="items")


class PlanChange(Base):
    __tablename__ = "plan_changes"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    key = Column(String, nullable=False)        # "i:<itemId>" or "t:<txnId>"
    amt = Column(BigInteger, nullable=False)       # paise, signed
    cause = Column(String, nullable=False)
    item_name = Column(String, default="")
    hidden = Column(Boolean, default=False)
    date = Column(String, nullable=False)
    approved_at = Column(String, nullable=False)
    after = Column(BigInteger, nullable=False)     # ES after this change

    plan = relationship("MonthlyPlan", back_populates="changes")


class ExceededRecord(Base):
    __tablename__ = "exceeded_records"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    item_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    date = Column(String, nullable=False)
    over = Column(BigInteger, nullable=False)      # paise
    before = Column(BigInteger, nullable=False)    # ES before
    after = Column(BigInteger, nullable=False)     # ES after
    hidden = Column(Boolean, default=False)

    plan = relationship("MonthlyPlan", back_populates="exceeded")


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(String, primary_key=True)
    user_id = user_fk()
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    item_id = Column(String, nullable=False)
    level = Column(String, nullable=False)  # Overspend Risk|Watch|Critical|Exceeded
    date = Column(String, nullable=False)
    read = Column(Boolean, default=False)

    plan = relationship("MonthlyPlan", back_populates="alerts")
