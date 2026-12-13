"""13 Dec 2026: the free first month, then a Google Play subscription checked by the server.
After the free month every data route answers 402 subscription_required until a plan is
bought; the billing routes keep working. Google is mocked here."""
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.user import User
from app.services import billing
from tests.conftest import auth, register

API = "/api/v1"


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.fixture
def play(monkeypatch):
    purchases = {}
    acks = []

    def fetch(token):
        if token not in purchases:
            raise billing.ApiError(422, "purchase_invalid")
        return purchases[token]
    monkeypatch.setattr(billing, "fetch_purchase", fetch)
    monkeypatch.setattr(billing, "acknowledge", lambda p, t: acks.append((p, t)) or True)
    return purchases, acks


def _purchase(user_id, product="hd_monthly", days=30, state="SUBSCRIPTION_STATE_ACTIVE", **kw):
    return {"subscriptionState": state, "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING",
            "externalAccountIdentifiers": {"obfuscatedExternalAccountId": user_id},
            "lineItems": [{"productId": product, "expiryTime": _iso(datetime.now(timezone.utc) + timedelta(days=days)),
                           "autoRenewingPlan": {"autoRenewEnabled": True}}], **kw}


def _expire_trial(db, user_id):
    u = db.get(User, user_id)
    u.trial_ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()


def test_new_user_is_on_the_free_month(client):
    t = register(client)
    s = client.get(f"{API}/billing/status", headers=auth(t)).json()
    assert s["state"] == "trial"
    left = datetime.fromisoformat(s["trial_ends_at"]) - datetime.now(timezone.utc)
    assert timedelta(days=29) < left <= timedelta(days=30)
    assert client.get(f"{API}/accounts", headers=auth(t)).status_code == 200


def test_after_the_free_month_everything_is_locked(client, db):
    t = register(client)
    _expire_trial(db, t["user"]["id"])
    h = auth(t)
    assert client.get(f"{API}/billing/status", headers=h).json()["state"] == "expired"
    for path in ("/accounts", "/transactions", "/plans", "/settings", "/reports/data"):
        r = client.get(f"{API}{path}", headers=h) if path != "/reports/data" else \
            client.post(f"{API}{path}", headers=h, json={"kind": "month"})
        assert r.status_code == 402 and r.json()["detail"] == "subscription_required", path
    assert client.post(f"{API}/backup/export", headers=h, json={}).status_code == 402
    # logout and the billing routes still work
    assert client.post(f"{API}/auth/logout", json={"refresh_token": t["refresh_token"]}).status_code in (200, 204)


def test_buying_unlocks_and_is_acknowledged(client, db, play):
    purchases, acks = play
    t = register(client)
    uid = t["user"]["id"]
    _expire_trial(db, uid)
    purchases["tok-1234567890"] = _purchase(uid, "hd_yearly", days=365)
    r = client.post(f"{API}/billing/verify", headers=auth(t),
                    json={"product_id": "hd_yearly", "purchase_token": "tok-1234567890"})
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "active" and r.json()["product_id"] == "hd_yearly"
    assert acks == [("hd_yearly", "tok-1234567890")]
    assert client.get(f"{API}/accounts", headers=auth(t)).status_code == 200


def test_invalid_or_foreign_purchases_are_refused(client, db, play):
    purchases, _ = play
    t = register(client)
    uid = t["user"]["id"]
    _expire_trial(db, uid)
    h = auth(t)
    r = client.post(f"{API}/billing/verify", headers=h, json={"product_id": "hd_monthly", "purchase_token": "nope-123456789"})
    assert r.status_code == 422 and r.json()["detail"] == "purchase_invalid"
    r = client.post(f"{API}/billing/verify", headers=h, json={"product_id": "hd_lifetime", "purchase_token": "tok-x123456789"})
    assert r.status_code == 422 and r.json()["detail"] == "unknown_product"
    purchases["tok-other12345"] = _purchase("someone-else")
    r = client.post(f"{API}/billing/verify", headers=h, json={"product_id": "hd_monthly", "purchase_token": "tok-other12345"})
    assert r.status_code == 409 and r.json()["detail"] == "purchase_other_account"
    # the same token cannot be claimed by a second account
    purchases["tok-mine123456"] = _purchase(uid)
    assert client.post(f"{API}/billing/verify", headers=h,
                       json={"product_id": "hd_monthly", "purchase_token": "tok-mine123456"}).status_code == 200
    t2 = register(client, email="b@hisab.dev")
    purchases["tok-mine123456"]["externalAccountIdentifiers"] = {}
    r = client.post(f"{API}/billing/verify", headers=auth(t2), json={"product_id": "hd_monthly", "purchase_token": "tok-mine123456"})
    assert r.status_code == 409


def test_expired_or_pending_plan_does_not_unlock(client, db, play):
    purchases, _ = play
    t = register(client)
    uid = t["user"]["id"]
    _expire_trial(db, uid)
    purchases["tok-old1234567"] = _purchase(uid, days=-1, state="SUBSCRIPTION_STATE_EXPIRED")
    purchases["tok-pend123456"] = _purchase(uid, state="SUBSCRIPTION_STATE_PENDING")
    for tok in ("tok-old1234567", "tok-pend123456"):
        r = client.post(f"{API}/billing/verify", headers=auth(t), json={"product_id": "hd_monthly", "purchase_token": tok})
        assert r.status_code == 200 and r.json()["state"] == "expired"
    assert client.get(f"{API}/accounts", headers=auth(t)).status_code == 402
    # a cancelled plan still runs to the end of its period
    purchases["tok-canc123456"] = _purchase(uid, days=5, state="SUBSCRIPTION_STATE_CANCELED")
    r = client.post(f"{API}/billing/verify", headers=auth(t), json={"product_id": "hd_monthly", "purchase_token": "tok-canc123456"})
    assert r.json()["state"] == "active"


def test_play_notification_updates_the_plan(client, db, play, monkeypatch):
    purchases, _ = play
    monkeypatch.setattr(settings, "GOOGLE_PLAY_RTDN_TOKEN", "secret-rtdn")
    t = register(client)
    uid = t["user"]["id"]
    _expire_trial(db, uid)
    purchases["tok-renew12345"] = _purchase(uid, days=2)
    client.post(f"{API}/billing/verify", headers=auth(t), json={"product_id": "hd_monthly", "purchase_token": "tok-renew12345"})
    purchases["tok-renew12345"] = _purchase(uid, days=-1, state="SUBSCRIPTION_STATE_EXPIRED")
    msg = {"message": {"data": base64.b64encode(json.dumps({"subscriptionNotification": {
        "notificationType": 13, "purchaseToken": "tok-renew12345", "subscriptionId": "hd_monthly"}}).encode()).decode()}}
    assert client.post(f"{API}/billing/rtdn?token=wrong", json=msg).status_code == 403
    assert client.post(f"{API}/billing/rtdn?token=secret-rtdn", json=msg).status_code == 200
    assert client.get(f"{API}/billing/status", headers=auth(t)).json()["state"] == "expired"


def test_switch_off(client, db, monkeypatch):
    monkeypatch.setattr(settings, "SUBSCRIPTION_ENFORCED", False)
    t = register(client)
    _expire_trial(db, t["user"]["id"])
    assert client.get(f"{API}/accounts", headers=auth(t)).status_code == 200


def test_not_configured_is_a_clear_error(client, db, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", "")
    t = register(client)
    r = client.post(f"{API}/billing/verify", headers=auth(t), json={"product_id": "hd_monthly", "purchase_token": "tok-12345678901"})
    assert r.status_code == 503 and r.json()["detail"] == "billing_not_configured"
