"""Subscription endpoints (13 Dec 2026). They work after the free month has ended too, so the
app can always show the plans and accept a purchase."""
import base64
import json

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.errors import ApiError
from app.models.user import User
from app.services import billing

router = APIRouter(prefix="/billing", tags=["billing"])


class VerifyIn(BaseModel):
    product_id: str = Field(max_length=100)
    purchase_token: str = Field(min_length=10, max_length=4096)


@router.get("/status")
def get_status(db: Session = Depends(get_db), user: User = Depends(get_current_user),
               x_device: Optional[str] = Header(None, max_length=128)):
    # Phones already signed in before 13 Dec send their id here, so they are remembered too.
    if x_device:
        billing.claim_trial(db, user, x_device)
        db.commit()
    return billing.status(db, user)


@router.post("/verify")
def verify(body: VerifyIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The phone bought (or restored) a plan: check the token with Google, store it, and
    acknowledge it (Play refunds a purchase that is not acknowledged within 3 days)."""
    if body.product_id not in settings.subscription_products:
        raise ApiError(422, "unknown_product")
    data = billing.fetch_purchase(body.purchase_token)
    row = billing.apply_purchase(db, user.id, body.purchase_token, data, body.product_id)
    db.commit()
    if not row.acknowledged and row.state in billing.ENTITLED:
        if billing.acknowledge(row.product_id, body.purchase_token):
            row.acknowledged = True
            db.commit()
    return billing.status(db, user)


@router.post("/rtdn")
async def rtdn(request: Request, token: str = Query(""), db: Session = Depends(get_db)):
    """Google Play real-time developer notifications through a Pub/Sub push subscription:
    renewals, cancellations and expiries update the stored plan without the app open."""
    if not settings.GOOGLE_PLAY_RTDN_TOKEN or token != settings.GOOGLE_PLAY_RTDN_TOKEN:
        raise ApiError(403, "forbidden")
    try:
        envelope = await request.json()
        msg = json.loads(base64.b64decode(envelope["message"]["data"]))
    except Exception:
        return {"ok": True}   # not a Play message: acknowledged so Pub/Sub does not retry
    note = msg.get("subscriptionNotification")
    if not note or not note.get("purchaseToken"):
        return {"ok": True}
    tok = note["purchaseToken"]
    try:
        data = billing.fetch_purchase(tok)
        billing.apply_purchase(db, None, tok, data, note.get("subscriptionId"))
        db.commit()
    except ApiError as e:
        if e.status_code >= 500:
            raise   # Google unreachable: Pub/Sub retries later
    return {"ok": True}
