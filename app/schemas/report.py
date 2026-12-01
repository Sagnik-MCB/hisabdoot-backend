from pydantic import BaseModel
from typing import Optional, List, Dict, Any


class ReportPeriod(BaseModel):
    kind: str = "month"      # day|week|month|fy|custom
    date: Optional[str] = None
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    inc_hidden: bool = False


class ChartRow(BaseModel):
    k: str
    v: List[int]
    c: Optional[str] = None
    m: Optional[int] = None


class ReportData(BaseModel):
    label: str
    from_date: str
    to_date: str
    inc: int
    exp: int
    bal: int
    rate: Optional[int]
    omitted: bool
    es: Optional[int]
    es_mk: Optional[str]
    # chart data
    ive: List[ChartRow]
    daily: List[ChartRow]
    trend: List[ChartRow]
    cats: List[ChartRow]
    sources: List[ChartRow]
    budget: List[ChartRow]
    accts: List[ChartRow]
    exceeded: List[Any]
    top: List[Any]
    # raw transactions for the table
    transactions: List[Any] = []
