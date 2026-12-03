from pydantic import BaseModel, Field
from typing import Optional, List


class PlanItemCreate(BaseModel):
    name: str = ""
    E: int = Field(ge=0)
    type: str = "daily"
    due: Optional[int] = None
    hidden: bool = False
    enc_name: Optional[str] = None   # HIS-18 ciphertext
    enc_note: Optional[str] = None


class PlanItemUpdate(BaseModel):
    name: Optional[str] = None
    E: Optional[int] = None
    type: Optional[str] = None
    due: Optional[int] = None
    hidden: Optional[bool] = None
    done: Optional[bool] = None
    enc_name: Optional[str] = None
    enc_note: Optional[str] = None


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
    enc_name: Optional[str] = None
    enc_note: Optional[str] = None
    # computed fields
    spent: int = 0
    remaining: int = 0
    today_spent: int = 0
    limit: int = 0
    can: int = 0                  # clamped >= 0
    today_left: int = 0           # signed: limit - spent today (negative = over today's limit)
    forecast: int = 0
    pct: float = 0.0
    status: str = "Safe"          # Safe | Overspend Risk | Watch | Critical | Exceeded | Completed
    forecast_over: bool = False   # F above E (forecast above estimate)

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
    month_key: str = Field(pattern=r"^\d{4}-\d{2}$")
    M: int = Field(ge=0)
    items: List[PlanItemCreate]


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
    start_es: int = 0             # M - sum(plan_e)
    approved_es: int = 0
    formula_es: int = 0
    forecast_es: int = 0
    pending_count: int = 0
    pending_delta: int = 0        # sum of all pending change amounts (incl. hidden, BR-06)

    class Config:
        from_attributes = True


class CloseMonthRequest(BaseModel):
    month_key: str


class ApproveRequest(BaseModel):
    keys: List[str]
    month_key: Optional[str] = None
