"""2 Jan 2027: forgot password on the login screen, proved with the app password or the
recovery key (POST /auth/reset-password)."""
from tests.conftest import PW, auth, onboard, register

API = "/api/v1"
EMAIL = "a@hisab.dev"


def _reset(client, credential, method="password", new="brand-new-pw-1", email=EMAIL):
    return client.post(f"{API}/auth/reset-password", json={
        "email": email, "method": method, "credential": credential, "new_password": new,
        "device_id": "phone-" + email})


def _login(client, password, email=EMAIL):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


def test_reset_with_app_password_logs_in_and_ends_old_sessions(client):
    t = register(client)
    onboard(client, t, "app-pass-1")
    r = _reset(client, "app-pass-1")
    assert r.status_code == 200, r.text
    assert r.json()["user"]["email"] == EMAIL and r.json()["access_token"]
    assert client.get(f"{API}/auth/me", headers=auth(r.json())).status_code == 200
    assert _login(client, "brand-new-pw-1").status_code == 200
    assert _login(client, PW).status_code == 401
    # sessions from before the reset are ended
    assert client.get(f"{API}/auth/me", headers=auth(t)).status_code == 401
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_reset_with_recovery_key(client):
    t = register(client)
    unlock = onboard(client, t, "app-pass-1")
    key = client.post(f"{API}/settings/recovery-key/initial", headers=auth(t, unlock)).json()["key"]
    assert _reset(client, key, "password").status_code == 401        # a key is not the app password
    r = _reset(client, " " + key.replace("-", " ").lower(), "recovery")  # same forgiving format
    assert r.status_code == 200, r.text
    assert _login(client, "brand-new-pw-1").status_code == 200


def test_same_answer_for_wrong_secret_unknown_email_and_no_app_lock(client):
    t = register(client)
    onboard(client, t, "app-pass-1")
    register(client, "b@hisab.dev")                                   # no app lock set up
    for r in (_reset(client, "wrong-pass"),
              _reset(client, "app-pass-1", email="nobody@hisab.dev"),
              _reset(client, "anything", email="b@hisab.dev"),
              _reset(client, "AAAA-BBBB-CCCC-DDDD", "recovery")):     # no recovery key set
        assert r.status_code == 401 and r.json()["detail"] == "reset_failed"
    assert _login(client, PW).status_code == 200                      # nothing changed


def test_guessing_is_limited(client):
    t = register(client)
    onboard(client, t, "app-pass-1")
    codes = [_reset(client, f"guess-{i}").status_code for i in range(6)]
    assert 429 in codes                                               # locked after a few wrong tries
    assert _reset(client, "app-pass-1").status_code == 429            # even the right one waits
    assert _login(client, PW).status_code == 200


def test_new_password_rules(client):
    t = register(client)
    onboard(client, t, "app-pass-1")
    assert _reset(client, "app-pass-1", new="short").status_code == 422
    assert client.post(f"{API}/auth/reset-password", json={
        "email": EMAIL, "method": "pin", "credential": "x", "new_password": "long-enough-1"}).status_code == 422
