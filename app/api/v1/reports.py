import re
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import ensure_strong_unlock, get_current_user, require_strong_unlock, unlock_method
from app.core.errors import ApiError
from app.models.plan import MonthlyPlan, PlanItem
from app.models.transaction import Transaction
from app.models.user import User
from app.schemas.report import HiddenRef, HiddenRefsOut, ReportData, ReportPeriod
from app.services.calc import hidden_item_ids
from app.services.report import _range, build_html_report, build_report_data

router = APIRouter(prefix="/reports", tags=["reports"])


def _check_hidden(period: ReportPeriod, method: Optional[str]) -> None:
    """HIS-71 (decision 06 Dec 2026): hidden data goes into a report only with the password or
    biometric (a pattern only reveals), and decrypted names/notes only come with inc_hidden."""
    if period.inc_hidden:
        ensure_strong_unlock(method)
    elif period.names or period.notes:
        raise ApiError(422, "validation_error")


@router.post("/data", response_model=ReportData)
def get_report_data(period: ReportPeriod, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user),
                    method: Optional[str] = Depends(unlock_method)):
    _check_hidden(period, method)
    return build_report_data(db, user.id, period)


def _filename(label: str) -> str:
    return "HisabDoot_" + (re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") or "report") + ".html"


@router.post("/html")
def get_report_html(
    period: ReportPeriod,
    hide_amounts: bool = False,
    hide_notes: bool = False,
    pages: Optional[str] = None,  # comma-sep indices "0,1,2,3,4,5"
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    method: Optional[str] = Depends(unlock_method),
):
    _check_hidden(period, method)
    page_list = [int(x) for x in pages.split(",") if x.strip().isdigit() and 0 <= int(x) <= 5] \
        if pages else list(range(6))
    page_list = sorted(set(page_list)) or list(range(6))
    html = build_html_report(db, user.id, period, page_list, hide_amounts, hide_notes)
    name = _filename(_range(period)[2])
    return HTMLResponse(content=html, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Filename": name,
        "Access-Control-Expose-Headers": "X-Filename, Content-Disposition",
    })


@router.get("/hidden-refs", response_model=HiddenRefsOut, dependencies=[Depends(require_strong_unlock)])
def hidden_refs(from_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
                to_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """HIS-71: the encrypted names of hidden items and notes of hidden entries in a range, for the
    phone to decrypt before it asks for a report that includes hidden data."""
    a, b = sorted([from_date, to_date])
    items = (db.query(PlanItem).join(MonthlyPlan, PlanItem.plan_id == MonthlyPlan.id)
             .filter(MonthlyPlan.user_id == user.id, PlanItem.hidden == True,  # noqa: E712
                     MonthlyPlan.month_key >= a[:7], MonthlyPlan.month_key <= b[:7],
                     PlanItem.enc_name.isnot(None)).all())
    hid = hidden_item_ids(db, user.id)
    txs = db.query(Transaction).filter(Transaction.user_id == user.id, Transaction.date >= a,
                                       Transaction.date <= b, Transaction.enc_note.isnot(None)).all()
    return HiddenRefsOut(
        items=[HiddenRef(id=i.id, enc=i.enc_name) for i in items],
        notes=[HiddenRef(id=t.id, enc=t.enc_note) for t in txs if t.hidden or t.item_id in hid],
    )
