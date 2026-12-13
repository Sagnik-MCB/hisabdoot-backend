"""13 Dec 2026: one free month per phone. A second account on the same phone starts with its
free month already ended; the month starts at the first sign-in from a phone."""
from app.models.user import TrialDevice
from app.services import billing
from tests.conftest import PW, auth

API = "/api/v1"


def _reg(client, email, device=None):
    body = {"email": email, "password": PW}
    if device is not None:
        body["device_id"] = device
    r = client.post(f"{API}/auth/register", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _login(client, email, device=None):
    body = {"email": email, "password": PW}
    if device is not None:
        body["device_id"] = device
    r = client.post(f"{API}/auth/login", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _state(client, tok, device=None):
    h = auth(tok)
    if device:
        h["X-Device"] = device
    return client.get(f"{API}/billing/status", headers=h).json()


def test_first_account_on_phone_gets_free_month(client):
    tok = _reg(client, "one@hisab.dev", "android-aaa")
    st = _state(client, tok)
    assert st["state"] == "trial" and st["trial_ends_at"] and st["had_free_month"] is True
    assert client.get(f"{API}/accounts", headers=auth(tok)).status_code == 200


def test_second_account_on_same_phone_gets_none(client):
    _reg(client, "one@hisab.dev", "android-aaa")
    tok = _reg(client, "two@hisab.dev", "android-aaa")
    st = _state(client, tok)
    assert st["state"] == "expired" and st["had_free_month"] is False
    r = client.get(f"{API}/accounts", headers=auth(tok))
    assert r.status_code == 402 and r.json()["detail"] == "subscription_required"
    # the first account logging in again on its own phone keeps its month
    tok1 = _login(client, "one@hisab.dev", "android-aaa")
    assert _state(client, tok1)["state"] == "trial"


def test_other_phone_gets_its_own_month(client):
    _reg(client, "one@hisab.dev", "android-aaa")
    tok = _reg(client, "two@hisab.dev", "android-bbb")
    assert _state(client, tok)["state"] == "trial"


def test_month_waits_for_a_phone(client):
    # registered without a phone id (web): no month yet, then the first phone login starts it
    tok = _reg(client, "web@hisab.dev")
    assert _state(client, tok)["state"] == "expired"
    tok = _login(client, "web@hisab.dev", "android-ccc")
    assert _state(client, tok)["state"] == "trial"
    # and on a phone that already gave a month, the web account gets none
    _reg(client, "web2@hisab.dev")
    tok2 = _login(client, "web2@hisab.dev", "android-ccc")
    assert _state(client, tok2)["state"] == "expired"


def test_login_does_not_restart_month(client, db):
    tok = _reg(client, "one@hisab.dev", "android-aaa")
    end = _state(client, tok)["trial_ends_at"]
    tok = _login(client, "one@hisab.dev", "android-zzz")
    assert _state(client, tok)["trial_ends_at"] == end
    # the new phone is remembered for this account: a new account there gets no month
    tok3 = _reg(client, "three@hisab.dev", "android-zzz")
    assert _state(client, tok3)["state"] == "expired"


def test_status_header_remembers_signed_in_phone(client, db):
    tok = _reg(client, "one@hisab.dev")          # e.g. signed in before this update
    _login(client, "one@hisab.dev", "android-old")  # starts the month on that phone
    _state(client, tok, "android-old2")          # status from another signed-in phone
    tok2 = _reg(client, "two@hisab.dev", "android-old2")
    assert _state(client, tok2)["state"] == "expired"


def test_only_a_hash_is_stored(client, db):
    _reg(client, "one@hisab.dev", "android-aaa")
    rows = db.query(TrialDevice).all()
    assert len(rows) == 1 and rows[0].device_hash == billing.device_hash("android-aaa")
    assert "android-aaa" not in rows[0].device_hash
