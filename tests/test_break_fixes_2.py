"""2nd break test 09 Dec 2026: lockout races, unlock after password change, recovery key
before onboarding, recurring dates and months without a plan."""
import copy
import threading

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.calc import add_month, today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


@pytest.fixture
def c():
    with TestClient(app, raise_server_exceptions=False) as x:
        yield x


def test_parallel_guesses_hit_the_lockout(c):
    a = register(c); onboard(c, a, pattern="12369"); h = auth(a)
    res = []

    def guess(p):
        res.append(c.post(f"{API}/settings/unlock", headers=h,
                          json={"method": "pattern", "credential": p}).status_code)
    ths = [threading.Thread(target=guess, args=(f"{1000 + i}",)) for i in range(30)]
    [t.start() for t in ths]; [t.join() for t in ths]
    assert res.count(401) <= 3 and res.count(429) >= 27
    s = c.get(f"{API}/settings", headers=h).json()
    assert s["fails"] == 3 and s["locked_until"] > 0


def test_lockout_still_counts_and_resets(c):
    a = register(c); onboard(c, a); h = auth(a)
    for i in (1, 2):
        r = c.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "x"})
        assert r.status_code == 401 and r.json()["fails"] == i and r.json()["locked_until"] == 0
    ok = c.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "app-pass-1"})
    assert ok.status_code == 200      # the right password on the 3rd try is not locked out
    s = c.get(f"{API}/settings", headers=h).json()
    assert s["fails"] == 0 and s["locked_until"] == 0


def test_change_password_guesses_are_limited(c):
    a = register(c); u = onboard(c, a); hu = auth(a, u)
    codes = [c.post(f"{API}/settings/change-password", headers=hu,
                    json={"current_password": f"wrong{i}", "new_password": "newpass-1"}).status_code
             for i in range(6)]
    assert codes[:3] == [401, 401, 401] and set(codes[3:]) == {429}


def test_unlock_ends_with_password_change_and_reset(c):
    a = register(c); u = onboard(c, a); h = auth(a)
    key = c.post(f"{API}/settings/recovery-key/initial", headers=auth(a, u)).json()["key"]
    r = c.post(f"{API}/settings/change-password", headers=auth(a, u),
               json={"current_password": "app-pass-1", "new_password": "second-pw"})
    assert r.status_code == 200
    u2 = r.json()["unlock_token"]
    assert c.post(f"{API}/backup/export", headers=auth(a, u)).status_code == 403
    assert c.post(f"{API}/backup/export", headers=auth(a, u2)).status_code == 200
    r = c.post(f"{API}/settings/reset-password", headers=h, json={"recovery_key": key, "new_password": "third-pw-1"})
    assert r.status_code == 200
    assert c.post(f"{API}/backup/export", headers=auth(a, u2)).status_code == 403
    assert c.post(f"{API}/backup/export", headers=auth(a, r.json()["unlock_token"])).status_code == 200


def test_recovery_key_needs_onboarding_and_unlock(c):
    a = register(c); h = auth(a)
    assert c.post(f"{API}/settings/recovery-key/initial", headers=h).status_code == 403
    u = onboard(c, a)
    assert c.post(f"{API}/settings/recovery-key/initial", headers=h).status_code == 403
    assert c.post(f"{API}/settings/recovery-key/initial", headers=auth(a, u)).status_code == 200


def test_recurring_dates_up_to_2100(c):
    a = register(c); h = auth(a)
    acc = c.get(f"{API}/accounts", headers=h).json()[0]
    cat = next(x for x in c.get(f"{API}/categories", headers=h).json() if x["kind"] == "expense")
    body = {"type": "expense", "name": "Rent", "amt": 5000, "freq": "monthly", "start": "2026-12-01",
            "acc": acc["id"], "cat": cat["id"]}
    for k, v in (("last", "9999-12-31"), ("start", "9999-12-31"), ("start", "2101-01-01")):
        assert c.post(f"{API}/recurring", headers=h, json={**body, k: v}).status_code == 422
    rec = c.post(f"{API}/recurring", headers=h, json=body).json()
    assert c.put(f"{API}/recurring/{rec['id']}", headers=h, json={"last": "9999-12-31"}).status_code == 422
    assert c.get(f"{API}/recurring", headers=h).status_code == 200


def test_recurring_goes_on_past_a_month_without_plan(c):
    a = register(c); u = onboard(c, a); h = auth(a)
    acc = c.get(f"{API}/accounts", headers=h).json()[0]
    cat = next(x for x in c.get(f"{API}/categories", headers=h).json() if x["kind"] == "expense")
    mk = today_str()[:7]
    m2, m1 = add_month(mk, -2), add_month(mk, -1)
    make_plan(c, h, m1)
    make_plan(c, h, mk)
    c.post(f"{API}/recurring", headers=h, json={"type": "expense", "name": "Netflix", "amt": 19900,
           "freq": "monthly", "start": f"{m2}-01", "acc": acc["id"], "cat": cat["id"]})
    first = c.post(f"{API}/recurring/post-due", headers=h).json()["posted"]
    assert first == ["Netflix", "Netflix"]                 # last month and this month
    dates = sorted(t["date"] for t in c.get(f"{API}/transactions", headers=h).json() if t.get("rec_id"))
    assert dates == [f"{m1}-01", f"{mk}-01"]
    assert c.post(f"{API}/recurring/post-due", headers=h).json()["posted"] == []
    # the month without a plan is posted once its plan is saved, only once
    make_plan(c, h, m2)
    assert c.post(f"{API}/recurring/post-due", headers=h).json()["posted"] == ["Netflix"]
    assert c.post(f"{API}/recurring/post-due", headers=h).json()["posted"] == []
    dates = sorted(t["date"] for t in c.get(f"{API}/transactions", headers=h).json() if t.get("rec_id"))
    assert dates == [f"{m2}-01", f"{m1}-01", f"{mk}-01"]
    # the waiting dates survive a backup round trip, and bad ones are refused
    bk = c.post(f"{API}/backup/export", headers=auth(a, u)).json()
    bad = copy.deepcopy(bk)
    bad["data"]["recurring"][0]["skipped"] = "not-a-date"
    r = c.post(f"{API}/backup/import", headers=auth(a, u), json=bad)
    assert r.status_code == 422 and r.json()["reason"] == "recurring[0].skipped"
