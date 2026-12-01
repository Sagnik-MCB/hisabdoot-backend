from sqlalchemy import Column, String, Integer, Boolean, ForeignKey, JSON, Float
from sqlalchemy.orm import relationship
from app.core.database import Base


class MonthlyPlan(Base):
    __tablename__ = "monthly_plans"

    id = Column(String, primary_key=True)
    month_key = Column(String, nullable=False, unique=True)  # "YYYY-MM"
    M = Column(Integer, nullable=False)   # money in hand, paise
    saved_at = Column(String, nullable=False)  # ISO date string
    closed_date = Column(String, nullable=True)
    closed_start_es = Column(Integer, nullable=True)
    closed_end_es = Column(Integer, nullable=True)
    closed_estimates = Column(Integer, nullable=True)
    closed_actual = Column(Integer, nullable=True)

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
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    name = Column(String, nullable=False)
    E = Column(Integer, nullable=False)         # estimate, paise
    plan_e = Column(Integer, nullable=True)     # estimate at plan creation
    type = Column(String, nullable=False, default="daily")  # daily|fixed|occasional
    due = Column(Integer, nullable=True)        # day of month for fixed
    done = Column(Boolean, default=False)
    done_date = Column(String, nullable=True)
    hidden = Column(Boolean, default=False)
    removed = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)
    alerted = Column(JSON, default=dict)        # {itemId:status -> 1}

    plan = relationship("MonthlyPlan", back_populates="items")


class PlanChange(Base):
    __tablename__ = "plan_changes"

    id = Column(String, primary_key=True)
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    key = Column(String, nullable=False)        # "i:<itemId>" or "t:<txnId>"
    amt = Column(Integer, nullable=False)       # paise, signed
    cause = Column(String, nullable=False)
    item_name = Column(String, default="")
    hidden = Column(Boolean, default=False)
    date = Column(String, nullable=False)
    approved_at = Column(String, nullable=False)
    after = Column(Integer, nullable=False)     # ES after this change

    plan = relationship("MonthlyPlan", back_populates="changes")


class ExceededRecord(Base):
    __tablename__ = "exceeded_records"

    id = Column(String, primary_key=True)
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    item_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    date = Column(String, nullable=False)
    over = Column(Integer, nullable=False)      # paise
    before = Column(Integer, nullable=False)    # ES before
    after = Column(Integer, nullable=False)     # ES after
    hidden = Column(Boolean, default=False)

    plan = relationship("MonthlyPlan", back_populates="exceeded")


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(String, primary_key=True)
    plan_id = Column(String, ForeignKey("monthly_plans.id"), nullable=False)
    item_id = Column(String, nullable=False)
    level = Column(String, nullable=False)  # Watch|Critical|Exceeded
    date = Column(String, nullable=False)
    read = Column(Boolean, default=False)

    plan = relationship("MonthlyPlan", back_populates="alerts")
