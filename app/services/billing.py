"""Subscription state and Google Play purchase checks (13 Dec 2026).

The free first month starts at the first register/login from a phone, once per phone
(claim_trial; users.trial_ends_at). After it, the app needs a
Play subscription that this server has checked with the Google Play Developer API. The phone
never decides by itself: it sends the purchase token, the server asks Google."""
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from jose import jwt
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ApiError
from app.core.security import new_id
from app.models.user import TRIAL_DAYS, Subscription, TrialDevice, User

SCOPE = "https://www.googleapis.com/auth/androidpublisher"
API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
log = logging.getLogger("hisabdoot.billing")
# Play states that give access until expiry (a cancelled plan runs to the end of its period)
ENTITLED = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD",
            "SUBSCRIPTION_STATE_CANCELED"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def active_subscription(db: Session, user_id: str) -> Optional[Subscription]:
    t = now()
    best = None
    for s in db.query(Subscription).filter(Subscription.user_id == user_id).all():
        exp = aware(s.expires_at)
        if s.state in ENTITLED and exp and exp > t and (best is None or exp > aware(best.expires_at)):
            best = s
    return best


def device_hash(device_id: str) -> str:
    """HMAC of the phone's Android ID, so the ID itself is never stored."""
    return hmac.new(settings.SECRET_KEY.encode(), device_id.strip().encode(), hashlib.sha256).hexdigest()


def claim_trial(db: Session, user: User, device_id: Optional[str]) -> None:
    """13 Dec 2026: one free month per phone. Called at register, login and status.

    - The account's month starts here, at its first sign-in from a phone, unless that phone
      already gave a free month to another account: then it starts already ended.
    - The phone is remembered for the first account seen on it.
    Without a device id (web, old app) nothing changes, so the month waits for the phone."""
    if not device_id or not device_id.strip():
        return
    h = device_hash(device_id)
    row = db.get(TrialDevice, h)
    if user.trial_ends_at is None:
        used = row is not None and row.user_id != user.id
        user.trial_ends_at = now() if used else now() + timedelta(days=TRIAL_DAYS)
    if row is None:
        db.add(TrialDevice(device_hash=h, user_id=user.id))


def status(db: Session, user: User) -> dict:
    sub = active_subscription(db, user.id)
    trial_end = aware(user.trial_ends_at)
    if sub:
        state = "active"
    elif trial_end is not None and trial_end > now():
        state = "trial"
    else:
        state = "expired"
    return {
        "state": state,
        "enforced": settings.SUBSCRIPTION_ENFORCED,
        "trial_ends_at": trial_end.isoformat() if trial_end else None,
        # False when the month never ran: a second account on a phone that already had one,
        # or an account not yet signed in from a phone
        "had_free_month": bool(trial_end and aware(user.created_at)
                               and trial_end - aware(user.created_at) > timedelta(days=1)),
        "expires_at": aware(sub.expires_at).isoformat() if sub else None,
        "product_id": sub.product_id if sub else None,
        "auto_renewing": bool(sub.auto_renewing) if sub else False,
        "products": settings.subscription_products,
        "server_time": now().isoformat(),
    }


def has_access(db: Session, user: User) -> bool:
    return not settings.SUBSCRIPTION_ENFORCED or status(db, user)["state"] != "expired"


# ── Google Play Developer API ────────────────────────────────────────────────

_token_cache: dict = {}


def _google_error(r: "httpx.Response") -> str:
    """Only Google's error code/reason/message, for the logs. Never the request, the key,
    the JSON or a token. Token endpoint: {"error", "error_description"}; Play API:
    {"error": {"code", "status", "message", "errors": [{"reason"}]}}."""
    try:
        body = r.json()
    except ValueError:
        return "(no JSON body)"
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, str):                                   # oauth2 token endpoint
        out = f"error={err} description={body.get('error_description', '')}"
    elif isinstance(err, dict):                                # androidpublisher
        reasons = ",".join(str(e.get("reason", "")) for e in err.get("errors") or [] if isinstance(e, dict))
        out = f"status={err.get('status', '')} reason={reasons} message={err.get('message', '')}"
    else:
        out = "(no error field)"
    return out[:300]


def _access_token() -> str:
    raw = settings.GOOGLE_PLAY_SERVICE_ACCOUNT_JSON.strip()
    if not raw:
        raise ApiError(503, "billing_not_configured")
    if _token_cache.get("exp", 0) > time.time() + 60:
        return _token_cache["tok"]
    try:
        info = json.loads(raw)
        iat = int(time.time())
        assertion = jwt.encode({"iss": info["client_email"], "scope": SCOPE,
                                "aud": info.get("token_uri", "https://oauth2.googleapis.com/token"),
                                "iat": iat, "exp": iat + 3600},
                               info["private_key"], algorithm="RS256",
                               headers={"kid": info.get("private_key_id")} if info.get("private_key_id") else None)
    except Exception as e:
        # class name only: the message of a JSON/key error can quote part of the key
        log.error("billing token: service account JSON could not be used (%s)", type(e).__name__)
        raise
    try:
        r = httpx.post(info.get("token_uri", "https://oauth2.googleapis.com/token"), timeout=15,
                       data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    except httpx.HTTPError as e:
        log.error("billing token: request to Google failed (%s)", type(e).__name__)
        raise
    if r.status_code != 200:
        log.error("billing token: billing_auth_failed HTTP %s %s", r.status_code, _google_error(r))
        raise ApiError(502, "billing_auth_failed")
    d = r.json()
    _token_cache.update(tok=d["access_token"], exp=time.time() + int(d.get("expires_in", 3600)))
    return d["access_token"]


def fetch_purchase(token: str) -> dict:
    """purchases.subscriptionsv2.get: the purchase as Google sees it."""
    pkg = settings.GOOGLE_PLAY_PACKAGE_NAME
    try:
        r = httpx.get(f"{API}/{pkg}/purchases/subscriptionsv2/tokens/{token}", timeout=15,
                      headers={"Authorization": f"Bearer {_access_token()}"})
    except httpx.HTTPError as e:
        log.error("billing check: request to Google failed (%s)", type(e).__name__)
        raise
    if r.status_code in (400, 404, 410):
        log.warning("billing check: purchase_invalid HTTP %s %s", r.status_code, _google_error(r))
        raise ApiError(422, "purchase_invalid")
    if r.status_code != 200:
        log.error("billing check: billing_check_failed HTTP %s package=%s %s",
                  r.status_code, pkg, _google_error(r))
        raise ApiError(502, "billing_check_failed")
    return r.json()


def acknowledge(product_id: str, token: str) -> bool:
    pkg = settings.GOOGLE_PLAY_PACKAGE_NAME
    r = httpx.post(f"{API}/{pkg}/purchases/subscriptions/{product_id}/tokens/{token}:acknowledge",
                   timeout=15, headers={"Authorization": f"Bearer {_access_token()}"}, json={})
    return r.status_code in (200, 204)


def _parse_time(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    return datetime.fromisoformat(v.replace("Z", "+00:00"))


def apply_purchase(db: Session, user_id: Optional[str], token: str, data: dict,
                   product_hint: Optional[str] = None) -> Subscription:
    """Store what Google says about a purchase token. user_id None = a notification from
    Google (the token must already be known)."""
    items = data.get("lineItems") or []
    item = max(items, key=lambda i: i.get("expiryTime") or "", default={}) if items else {}
    product = item.get("productId") or product_hint
    if product not in settings.subscription_products:
        raise ApiError(422, "unknown_product")
    owner = (data.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId")
    row = db.query(Subscription).filter(Subscription.purchase_token == token).first()
    if user_id is not None:
        if owner and owner != user_id:
            raise ApiError(409, "purchase_other_account")   # bought while signed in as someone else
        if row and row.user_id != user_id:
            raise ApiError(409, "purchase_other_account")
    elif row is None:
        raise ApiError(404, "purchase_unknown")
    if row is None:
        row = Subscription(id=new_id(), user_id=user_id, purchase_token=token)
        db.add(row)
    # an upgrade or a resubscribe replaces an older token: that one no longer gives access
    old = data.get("linkedPurchaseToken")
    if old:
        prev = db.query(Subscription).filter(Subscription.purchase_token == old).first()
        if prev and prev.user_id == row.user_id:
            prev.state = "SUBSCRIPTION_STATE_EXPIRED"
    row.product_id = product
    row.state = data.get("subscriptionState") or "SUBSCRIPTION_STATE_UNSPECIFIED"
    row.expires_at = _parse_time(item.get("expiryTime"))
    row.auto_renewing = bool((item.get("autoRenewingPlan") or {}).get("autoRenewEnabled"))
    row.acknowledged = data.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED" or row.acknowledged
    return row
