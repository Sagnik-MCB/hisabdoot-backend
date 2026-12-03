from datetime import timedelta

from app.core.security import create_token
from tests.conftest import PW, auth, register

API = "/api/v1"


def test_register_login_me_refresh_logout(client):
    tok = register(client, "Mixed.Case@Hisab.dev")
    assert tok["user"]["email"] == "mixed.case@hisab.dev"
    assert len(tok["user"]["id"]) == 32
    me = client.get(f"{API}/auth/me", headers=auth(tok))
    assert me.status_code == 200 and me.json()["email"] == "mixed.case@hisab.dev"

    r = client.post(f"{API}/auth/login", json={"email": "MIXED.case@hisab.dev", "password": PW})
    assert r.status_code == 200
    login = r.json()
    assert set(login) >= {"access_token", "refresh_token", "user"}

    r = client.post(f"{API}/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert r.status_code == 200
    rotated = r.json()
    assert rotated["refresh_token"] != login["refresh_token"]

    r = client.post(f"{API}/auth/logout", json={"refresh_token": rotated["refresh_token"]})
    assert r.status_code == 204
    r = client.post(f"{API}/auth/refresh", json={"refresh_token": rotated["refresh_token"]})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_refresh"


def test_refresh_reuse_revokes_all(client):
    tok = register(client)
    r1 = client.post(f"{API}/auth/refresh", json={"refresh_token": tok["refresh_token"]}).json()
    # reuse of the already-rotated token -> 401 and the whole family is revoked
    r = client.post(f"{API}/auth/refresh", json={"refresh_token": tok["refresh_token"]})
    assert r.status_code == 401
    r = client.post(f"{API}/auth/refresh", json={"refresh_token": r1["refresh_token"]})
    assert r.status_code == 401


def test_duplicate_email_and_validation(client):
    register(client, "dup@hisab.dev")
    r = client.post(f"{API}/auth/register", json={"email": "DUP@hisab.dev", "password": PW})
    assert r.status_code == 409 and r.json()["detail"] == "email_taken"
    r = client.post(f"{API}/auth/register", json={"email": "x@hisab.dev", "password": "short"})
    assert r.status_code == 422
    r = client.post(f"{API}/auth/register", json={"email": "not-an-email", "password": PW})
    assert r.status_code == 422


def test_wrong_password_generic_error(client):
    register(client)
    r1 = client.post(f"{API}/auth/login", json={"email": "a@hisab.dev", "password": "wrong-pass"})
    r2 = client.post(f"{API}/auth/login", json={"email": "nobody@hisab.dev", "password": "wrong-pass"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json() == {"detail": "invalid_credentials"}


def test_login_rate_limit(client):
    register(client)
    for _ in range(5):
        r = client.post(f"{API}/auth/login", json={"email": "a@hisab.dev", "password": "bad-bad-bad"})
        assert r.status_code == 401
    r = client.post(f"{API}/auth/login", json={"email": "a@hisab.dev", "password": PW})
    assert r.status_code == 429
    body = r.json()
    assert body["detail"] == "too_many_attempts" and 0 < body["retry_after"] <= 15 * 60
    # another email from the same IP is not blocked
    register(client, "b@hisab.dev")
    assert client.post(f"{API}/auth/login", json={"email": "b@hisab.dev", "password": PW}).status_code == 200


def test_protected_routes_need_token(client):
    for path in ["/accounts", "/categories", "/transactions", "/plans", "/settings", "/contacts",
                 "/recurring"]:
        r = client.get(API + path)
        assert r.status_code == 401 and r.json()["detail"] == "not_authenticated", path
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200


def test_expired_and_wrong_type_tokens(client):
    tok = register(client)
    uid = tok["user"]["id"]
    expired = create_token(uid, "access", timedelta(seconds=-5), tv=0)
    r = client.get(f"{API}/accounts", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and r.json()["detail"] == "token_expired"
    unlock = create_token(uid, "unlock", timedelta(seconds=60))
    r = client.get(f"{API}/accounts", headers={"Authorization": f"Bearer {unlock}"})
    assert r.status_code == 401


def test_cors_capacitor_origin(client):
    for origin in ["https://localhost", "http://localhost"]:
        r = client.options(f"{API}/auth/login", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST"})
        assert r.headers.get("access-control-allow-origin") == origin
