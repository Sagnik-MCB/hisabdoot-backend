from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_unlocked, get_current_user, unlock_state
from app.models.user import User
from app.schemas.report import ReportData, ReportPeriod
from app.services.report import build_html_report, build_report_data

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("/data", response_model=ReportData)
def get_report_data(period: ReportPeriod, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user), unlocked: bool = Depends(unlock_state)):
    if period.inc_hidden:
        ensure_unlocked(unlocked)
    return build_report_data(db, user.id, period)


@router.post("/html")
def get_report_html(
    period: ReportPeriod,
    hide_amounts: bool = False,
    hide_notes: bool = False,
    pages: Optional[str] = None,  # comma-sep indices "0,1,2,3,4,5"
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    unlocked: bool = Depends(unlock_state),
):
    if period.inc_hidden:
        ensure_unlocked(unlocked)
    page_list = [int(x) for x in pages.split(",") if x.strip().isdigit() and 0 <= int(x) <= 5] \
        if pages else list(range(6))
    html = build_html_report(db, user.id, period, page_list or list(range(6)), hide_amounts, hide_notes)
    return HTMLResponse(content=html)
