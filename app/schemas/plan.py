from pydantic import BaseModel, Field, StrictInt, model_validator
from typing import Dict, Literal, Optional, List

ItemType = Literal["daily", "fixed", "occasional"]
MAX_PAISE = 10_000_000_000   # ₹10 crore, same cap as an entry
# Break testing 09 Dec 2026: balances and money in hand get a cap too, so huge numbers are a 422
# and never overflow Postgres BIGINT (a 500). ₹1 lakh crore.
MAX_BALANCE = 10_000_000_000_000
MONTH_RE = r"^20\d{2}-(0[1-9]|1[0-2])$"   # 2000-01 .. 2099-12


class PlanItemCreate(BaseModel):
    """HIS-29 (ES-01): name, estimate above zero, type, and a due day for a fixed item."""
    name: str = Field("", max_length=60)
    E: StrictInt = Field(gt=0, le=MAX_PAISE)
    type: ItemType = "daily"
    due: Optional[int] = Field(None, ge=1, le=31)
    hidden: bool = False
    enc_name: Optional[str] = None   # HIS-18 ciphertext
    enc_note: Optional[str] = None

    @model_validator(mode="after")
    def _due_rule(self):
        if self.type == "fixed" and self.due is None:
            raise ValueError("due_required")
        if self.type != "fixed":
            self.due = None
        return self


class PlanItemUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=60)
    E: Optional[StrictInt] = Field(None, gt=0, le=MAX_PAISE)
    type: Optional[ItemType] = None
    due: Optional[int] = Field(None, ge=1, le=31)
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
    # HIS-39 (decision 06 Dec 2026): the record stays when the overspend is corrected
    now_over: int = 0             # current spending above the estimate, never below 0
    corrected: bool = False       # now_over < over: an entry was deleted or reduced

    class Config:
        from_attributes = True


class AlertOut(BaseModel):
    id: str
    item_id: str
    level: str
    date: str
    read: bool
    item_name: str = ""
    amt: int = 0                  # HIS-38: Exceeded -> the item's pending saving change


class AlertReadRequest(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=500)

    class Config:
        from_attributes = True


class MonthlyPlanCreate(BaseModel):
    month_key: str = Field(pattern=MONTH_RE)
    # 3rd break test 10 Dec 2026: money in hand equals the accounts' total, which is negative
    # when a card is spent beyond the cash; ge=0 made the month's plan impossible to save.
    M: StrictInt = Field(ge=-MAX_BALANCE, le=MAX_BALANCE)
    items: List[PlanItemCreate] = Field(default_factory=list, max_length=200)


class MonthlyPlanOut(BaseModel):
    id: str
    month_key: str
    M: int
    M0: Optional[int] = None      # money in hand when the plan was saved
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
    # HIS-87 (RM-10): days marked Pending, so budgets and forecasts may be off
    pending_days: int = 0         # in this month, up to today
    pending_days_total: int = 0   # in any month
    # HIS-97: the pending changes come with the plan (one request on app open, not two)
    pending: List[dict] = []

    class Config:
        from_attributes = True


class CloseMonthRequest(BaseModel):
    month_key: str


class ApproveRequest(BaseModel):
    keys: List[str]
    month_key: Optional[str] = None
    # HIS-35: the amount the user saw for each key; a key whose amount changed is not approved
    expected: Optional[Dict[str, int]] = None
