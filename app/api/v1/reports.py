from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from typing import Optional

from app.core.database import get_db
from app.schemas.report import ReportPeriod, ReportData
from app.services.report import build_report_data, build_html_report

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("/data", response_model=ReportData)
def get_report_data(period: ReportPeriod, db: Session = Depends(get_db)):
    return build_report_data(db, period)


@router.post("/html")
def get_report_html(
    period: ReportPeriod,
    hide_amounts: bool = False,
    hide_notes: bool = False,
    pages: Optional[str] = None,  # comma-sep indices "0,1,2,3,4,5"
    db: Session = Depends(get_db),
):
    page_list = [int(x) for x in pages.split(",")] if pages else list(range(6))
    html = build_html_report(db, period, page_list, hide_amounts, hide_notes)
    from fastapi.responses import HTMLResponse
    return HTMLResponse(content=html)
