"""Break testing 09 Dec 2026: every way found to break the server, now refused cleanly."""
import copy
import threading

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


@pytest.fixture
def c():
    with TestClient(app, raise_server_exceptions=False) as x:
        yield x


def _setup(c):
    a = register(c); h = auth(a)
    acc = c.get(f"{API}/accounts", headers=h).json()[0]
    cat = next(x for x in c.get(f"{API}/categories", headers=h).json() if x["kind"] == "expense")
    make_plan(c, h, "2026-12", [{"name": "Food", "E": 300000}], M=1000000)
    return a, h, acc, cat


def _unlinked(c, h, acc, cat, amt):
    t = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": amt, "date": "2026-12-02",
               "acc": acc["id"], "cat": cat["id"]}).json()
    return f"t:{t['id']}"


def _aes(c, h):
    return c.get(f"{API}/plans/2026-12", headers=h).json()["approved_es"]


def test_key_sent_twice_is_approved_once(c):
    _, h, acc, cat = _setup(c)
    k = _unlinked(c, h, acc, cat, 20000)
    before = _aes(c, h)
    assert c.post(f"{API}/plans/2026-12/approve", headers=h, json={"keys": [k, k, k]}).status_code == 200
    assert _aes(c, h) - before == -20000
    c.post(f"{API}/plans/2026-12/approve", headers=h, json={"keys": [k]})
    assert _aes(c, h) - before == -20000


def test_approvals_at_once_count_once(c):
    _, h, acc, cat = _setup(c)
    k = _unlinked(c, h, acc, cat, 30000)
    before = _aes(c, h)
    res = []
    th = [threading.Thread(target=lambda: res.append(c.post(f"{API}/plans/2026-12/approve", headers=h,
                                                             json={"keys": [k]}).status_code)) for _ in range(6)]
    [t.start() for t in th]; [t.join() for t in th]
    assert _aes(c, h) - before == -30000
    assert set(res) <= {200, 409} and 500 not in res


@pytest.mark.parametrize("mk", ["2026-13", "abcd-ef", "2026-1", "2026-00", "0000-01", "9" * 40])
def test_bad_month_is_422(c, mk):
    _, h, _, _ = _setup(c)
    for m, p in (("GET", f"/plans/{mk}"), ("GET", f"/plans/{mk}/money-in-hand"), ("GET", f"/plans/{mk}/pending"),
                 ("POST", f"/plans/{mk}/close"), ("PATCH", f"/plans/{mk}")):
        assert c.request(m, API + p, headers=h, json={}).status_code == 422, (m, p)
    assert c.post(f"{API}/plans", headers=h, json={"month_key": mk, "M": 0, "items": []}).status_code == 422


def test_huge_numbers_are_422(c):
    _, h, acc, _ = _setup(c)
    assert c.patch(f"{API}/plans/2026-12", headers=h, json={"M": 10 ** 20}).status_code == 422
    for op in (10 ** 14, 2 ** 63, "5", True):
        assert c.patch(f"{API}/accounts/{acc['id']}", headers=h, json={"opening": op}).status_code == 422, op


@pytest.mark.parametrize("amt", ["100", True, 1.5, 0, -1, 10 ** 20])
def test_amount_must_be_whole_paise(c, amt):
    _, h, acc, _ = _setup(c)
    r = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": amt, "date": "2026-12-02", "acc": acc["id"]})
    assert r.status_code == 422


@pytest.mark.parametrize("t", ["１２:００", "24:00", "9:00", "12:60"])
def test_time_ascii_hh_mm(c, t):
    _, h, acc, _ = _setup(c)
    r = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": "2026-12-02",
               "acc": acc["id"], "time": t})
    assert r.status_code == 422


def test_cipher_note_and_photo_limits(c):
    a, h, acc, _ = _setup(c)
    hu = auth(a, onboard(c, a))
    r = c.post(f"{API}/transactions", headers=hu, json={"type": "expense", "amt": 100, "date": "2026-12-02",
               "acc": acc["id"], "hidden": True, "enc_note": "A" * 5_000_000})
    assert r.status_code in (413, 422)   # 413: over the 2 MB body limit (3rd break test)
    t = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": "2026-12-02", "acc": acc["id"]}).json()
    assert c.put(f"{API}/transactions/{t['id']}/photo", headers=h, json={"data": "!!!notbase64", "mime": "image/jpeg"}).status_code == 422
    assert c.put(f"{API}/transactions/{t['id']}/photo", headers=h, json={"data": "/9j/4AAQ", "mime": "image/jpeg"}).status_code == 200


@pytest.mark.parametrize("name", ["", " ", "\u0000", "​\u0007"])
def test_account_name_must_be_readable(c, name):
    _, h, _, _ = _setup(c)
    assert c.post(f"{API}/accounts", headers=h, json={"name": name, "type": "bank", "opening": 0}).status_code == 422


@pytest.mark.parametrize("change", [{"amt": -500}, {"amt": 0}, {"amt": 10 ** 20}, {"type": "bogus"}, {"freq": "hourly"},
                                    {"start": "not-a-date"}, {"start": "0001-01-01"}, {"name": " "}, {"amt": "5"}])
def test_recurring_input_rules(c, change):
    _, h, acc, cat = _setup(c)
    body = {"type": "expense", "name": "Rent", "amt": 5000, "freq": "monthly", "start": "2026-12-01",
            "acc": acc["id"], "cat": cat["id"], **change}
    assert c.post(f"{API}/recurring", headers=h, json=body).status_code == 422


def test_post_due_skips_old_unusable_rows(c, db):
    from app.models.recurring import RecurringEntry
    a, h, acc, cat = _setup(c)
    me = c.get(f"{API}/auth/me", headers=h).json()["id"]
    db.add(RecurringEntry(id="bad1", user_id=me, type="bogus", name="x", amt=-5, freq="hourly", start="garbage",
                          last="", cat=cat["id"], acc=acc["id"], item_name="", hidden=False, active=True))
    db.commit()
    assert c.post(f"{API}/recurring/post-due", headers=h).status_code == 200
    assert c.get(f"{API}/recurring", headers=h).status_code == 200


@pytest.mark.parametrize("label,mut", [
    ("negative amt", lambda d: d["transactions"][0].update(amt=-999999)),
    ("huge amt", lambda d: d["transactions"][0].update(amt=10 ** 30)),
    ("bad date", lambda d: d["transactions"][0].update(date="garbage")),
    ("bad type", lambda d: d["transactions"][0].update(type="bogus")),
    ("bad time", lambda d: d["transactions"][0].update(time="99:99")),
    ("bad month", lambda d: d["plans"][0].update(month_key="zz")),
    ("negative E", lambda d: d["plan_items"][0].update(E=-10 ** 9)),
])
def test_backup_with_bad_values_is_refused(c, label, mut):
    a, h, acc, _ = _setup(c)
    hu = auth(a, onboard(c, a))
    c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": "2026-12-02", "acc": acc["id"]})
    good = c.post(f"{API}/backup/export", headers=hu).json()
    raw = copy.deepcopy(good)
    mut(raw["data"])
    r = c.post(f"{API}/backup/import", headers=hu, json=raw)
    assert r.status_code == 422 and r.json()["detail"] == "invalid_backup", label
    assert c.post(f"{API}/backup/import", headers=hu, json=good).status_code == 200
    assert c.get(f"{API}/plans", headers=h).status_code == 200
