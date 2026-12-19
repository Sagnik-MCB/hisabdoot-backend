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


# ── 19 Dec 2026: Railway logs say which Google step gave the 502 (no secrets logged) ──

class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture
def sa_json(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    raw = json.dumps({"client_email": "sa@example.iam.gserviceaccount.com", "private_key": pem,
                      "private_key_id": "kid-SECRET-1", "token_uri": "https://oauth2.googleapis.com/token"})
    monkeypatch.setattr(settings, "GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", raw)
    billing._token_cache.clear()
    yield pem
    billing._token_cache.clear()


def _no_secrets(text, pem):
    assert "PRIVATE KEY" not in text and pem.splitlines()[1] not in text
    assert "kid-SECRET-1" not in text and "tok-SECRET" not in text and "assertion" not in text


def test_token_failure_logs_google_reason_only(sa_json, monkeypatch, caplog):
    monkeypatch.setattr(billing.httpx, "post", lambda *a, **k: _Resp(400, {
        "error": "invalid_grant", "error_description": "Invalid JWT Signature."}))
    with caplog.at_level("ERROR", logger="hisabdoot.billing"), pytest.raises(billing.ApiError) as e:
        billing.fetch_purchase("tok-SECRET-purchase")
    assert e.value.status_code == 502
    assert "billing_auth_failed HTTP 400 error=invalid_grant description=Invalid JWT Signature." in caplog.text
    _no_secrets(caplog.text, sa_json)


def test_play_check_failure_logs_status_and_reason(sa_json, monkeypatch, caplog):
    monkeypatch.setattr(billing.httpx, "post", lambda *a, **k: _Resp(200, {"access_token": "tok-SECRET-access", "expires_in": 3600}))
    monkeypatch.setattr(billing.httpx, "get", lambda *a, **k: _Resp(401, {"error": {
        "code": 401, "status": "UNAUTHENTICATED",
        "message": "The current user has insufficient permissions to perform the requested operation.",
        "errors": [{"reason": "permissionDenied", "message": "x"}]}}))
    with caplog.at_level("ERROR", logger="hisabdoot.billing"), pytest.raises(billing.ApiError) as e:
        billing.fetch_purchase("tok-SECRET-purchase")
    assert (e.value.status_code, e.value.detail) == (502, "billing_check_failed")
    assert "billing_check_failed HTTP 401 package=dev.sagnikstudio.hisabdoot status=UNAUTHENTICATED reason=permissionDenied" in caplog.text
    _no_secrets(caplog.text, sa_json)


def test_bad_service_account_json_logs_class_only(monkeypatch, caplog):
    monkeypatch.setattr(settings, "GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", '{"client_email": "a", "private_key": "-----BEGIN PRIVATE KEY-----\\nSECRETPART\\n"}')
    billing._token_cache.clear()
    with caplog.at_level("ERROR", logger="hisabdoot.billing"), pytest.raises(Exception):
        billing.fetch_purchase("tok-SECRET-purchase")
    assert "service account JSON could not be used (" in caplog.text
    assert "SECRETPART" not in caplog.text and "PRIVATE KEY" not in caplog.text


def test_google_error_handles_odd_bodies():
    assert billing._google_error(_Resp(500, None)) == "(no JSON body)"
    assert billing._google_error(_Resp(500, ["x"])) == "(no error field)"
    assert len(billing._google_error(_Resp(500, {"error": "e", "error_description": "d" * 999}))) == 300
