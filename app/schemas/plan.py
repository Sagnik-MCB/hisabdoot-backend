from pydantic import BaseModel
from typing import Optional, List


class PlanItemCreate(BaseModel):
    name: str
    E: int
    type: str = "daily"
    due: Optional[int] = None
    hidden: bool = False


class PlanItemUpdate(BaseModel):
    name: Optional[str] = None
    E: Optional[int] = None
    type: Optional[str] = None
    due: Optional[int] = None
    hidden: Optional[bool] = None
    done: Optional[bool] = None


class PlanItemOut(BaseModel):
    id: str
    name: str
    E: int
    plan_e: Optional[int] = None
    type: str
    due: Optional[int] = None
    done: bool
    done_date: Optional[str] = None
    hidden: bool
    removed: bool
    # computed fields
    spent: int = 0
    remaining: int = 0
    today_spent: int = 0
    limit: int = 0
    can: int = 0
    forecast: int = 0
    pct: float = 0.0
    status: str = "Safe"

    class Config:
        from_attributes = True


class PlanChangeOut(BaseModel):
    id: str
    key: str
    amt: int
    cause: str
    item_name: str
    hidden: bool
    date: str
    approved_at: str
    after: int

    class Config:
        from_attributes = True


class ExceededRecordOut(BaseModel):
    id: str
    item_id: str
    name: str
    date: str
    over: int
    before: int
    after: int
    hidden: bool
    month_key: str = ""

    class Config:
        from_attributes = True


class AlertOut(BaseModel):
    id: str
    item_id: str
    level: str
    date: str
    read: bool

    class Config:
        from_attributes = True


class MonthlyPlanCreate(BaseModel):
    month_key: str
    M: int
    items: List[PlanItemCreate] = []


class MonthlyPlanOut(BaseModel):
    id: str
    month_key: str
    M: int
    saved_at: str
    closed_date: Optional[str] = None
    closed_start_es: Optional[int] = None
    closed_end_es: Optional[int] = None
    closed_estimates: Optional[int] = None
    closed_actual: Optional[int] = None
    items: List[PlanItemOut] = []
    changes: List[PlanChangeOut] = []
    alerts: List[AlertOut] = []
    exceeded: List[ExceededRecordOut] = []
    # computed
    approved_es: int = 0
    formula_es: int = 0
    forecast_es: int = 0
    pending_count: int = 0

    class Config:
        from_attributes = True


class CloseMonthRequest(BaseModel):
    month_key: str


class ApproveRequest(BaseModel):
    keys: List[str]
    month_key: str
