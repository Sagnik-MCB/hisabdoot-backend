"""3rd break test 10 Dec 2026: negative money in hand, parallel post-due and names, slow
inputs (tags, report range, old recurring), and size limits."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.calc import add_days, add_month, today_str
from tests.conftest import auth, make_plan, register

API = "/api/v1"


@pytest.fixture
def c():
    with TestClient(app, raise_server_exceptions=False) as x:
        yield x


def _setup(c):
    a = register(c); h = auth(a)
    acc = c.get(f"{API}/accounts", headers=h).json()[0]["id"]
    ex = next(x for x in c.get(f"{API}/categories", headers=h).json() if x["kind"] == "expense")["id"]
    return h, acc, ex


def _par(n, fn):
    out = [None] * n

    def run(i):
        out[i] = fn(i)
    ths = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in ths]; [t.join() for t in ths]
    return out


def test_plan_with_negative_money_in_hand(c):
    h, acc, ex = _setup(c)
    mk = today_str()[:7]; pm = add_month(mk, -1)
    make_plan(c, h, pm, [{"name": "Food", "E": 100}])
    r = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 500000, "date": f"{pm}-05",
                                                       "acc": acc, "cat": ex, "oneoff": True})
    assert r.status_code == 201, r.text
    bal = c.get(f"{API}/plans/{mk}/money-in-hand", headers=h).json()["balance"]
    assert bal < 0
    r = c.post(f"{API}/plans", headers=h, json={"month_key": mk, "M": bal, "items": [{"name": "Rent", "E": 1000}]})
    assert r.status_code == 201, r.text
    assert r.json()["M"] == bal
    assert c.get(f"{API}/plans/{mk}", headers=h).status_code == 200
    assert c.patch(f"{API}/plans/{mk}", headers=h, json={"M": bal - 100}).status_code == 200


def test_parallel_post_due_posts_once(c):
    h, acc, ex = _setup(c)
    mk = today_str()[:7]; pm = add_month(mk, -1)
    make_plan(c, h, pm); make_plan(c, h, mk)
    c.post(f"{API}/recurring", headers=h, json={"type": "expense", "name": "Gym", "amt": 100, "freq": "daily",
                                                "start": f"{pm}-01", "acc": acc, "cat": ex})
    rs = _par(6, lambda i: c.post(f"{API}/recurring/post-due", headers=h))
    assert all(r.status_code == 200 for r in rs), [r.status_code for r in rs]
    gym = [t["date"] for t in c.get(f"{API}/transactions", headers=h).json() if t.get("note") == "Gym"]
    assert len(gym) == len(set(gym)) and gym


def test_parallel_same_category_name(c):
    h, _, _ = _setup(c)
    rs = _par(6, lambda i: c.post(f"{API}/categories", headers=h, json={"name": "Dup", "kind": "expense"}))
    assert sorted(r.status_code for r in rs) == [201] + [409] * 5
    names = [x["name"] for x in c.get(f"{API}/categories", headers=h).json()]
    assert names.count("Dup") == 1


def test_many_tags_are_quick(c):
    h, acc, ex = _setup(c)
    make_plan(c, h)
    body = {"type": "expense", "amt": 100, "date": today_str(), "acc": acc, "cat": ex, "oneoff": True}
    t0 = time.time()
    r = c.post(f"{API}/transactions", headers=h, json={**body, "tags": [f"t{i}" for i in range(20000)]})
    assert r.status_code == 422 and time.time() - t0 < 5
    r = c.post(f"{API}/transactions", headers=h,
               json={**body, "tags": ["a", "A", " b "] + [f"t{i}" for i in range(100)]})
    assert r.status_code == 201 and r.json()["tags"][:2] == ["a", "b"] and len(r.json()["tags"]) == 20


def test_custom_report_range_is_limited(c):
    h, _, _ = _setup(c)
    r = c.post(f"{API}/reports/data", headers=h,
               json={"kind": "custom", "from_date": "2000-01-01", "to_date": "2100-12-31"})
    assert r.status_code == 422 and r.json()["detail"] == "range_too_long"
    r = c.post(f"{API}/reports/data", headers=h,
               json={"kind": "custom", "from_date": add_days(today_str(), -365 * 5), "to_date": today_str()})
    assert r.status_code == 200


def test_old_daily_recurring_is_quick(c):
    h, acc, ex = _setup(c)
    make_plan(c, h)
    for i in range(10):
        c.post(f"{API}/recurring", headers=h, json={"type": "expense", "name": f"R{i}", "amt": 100,
                                                    "freq": "daily", "start": "2000-01-01", "acc": acc, "cat": ex})
    t0 = time.time()
    r = c.post(f"{API}/recurring/post-due", headers=h)
    assert r.status_code == 200 and time.time() - t0 < 30
    t0 = time.time()
    assert c.post(f"{API}/recurring/post-due", headers=h).status_code == 200
    rec = c.get(f"{API}/recurring", headers=h).json()
    assert time.time() - t0 < 3
    assert all(x["next_due"] == add_days(today_str(), 1) for x in rec)


def test_next_due_monthly_end(c):
    h, acc, ex = _setup(c)
    r = c.post(f"{API}/recurring", headers=h, json={"type": "expense", "name": "M", "amt": 100,
                                                    "freq": "monthly", "start": "2001-01-31", "acc": acc, "cat": ex})
    nd = r.json()["next_due"]
    assert nd >= today_str() and nd[:7] in (today_str()[:7], add_month(today_str()[:7], 1))


def test_last_choice_and_days_size(c):
    h, _, _ = _setup(c)
    big = {f"k{i}": "x" for i in range(1500)}
    assert c.patch(f"{API}/settings/last-choice", headers=h, json=big).status_code == 422
    assert c.patch(f"{API}/settings/last-choice", headers=h, json={"acc": "y" * 600}).status_code == 422
    assert c.patch(f"{API}/settings/last-choice", headers=h, json={"acc": "a1"}).status_code == 200
    days = {add_days(today_str(), -i): "done" for i in range(500)}
    assert c.patch(f"{API}/settings/days", headers=h, json=days).status_code == 422


def test_counts_are_limited(c, monkeypatch):
    from app.api.v1 import accounts, categories
    h, _, _ = _setup(c)
    n = len(c.get(f"{API}/accounts", headers=h).json())
    monkeypatch.setattr(accounts, "MAX_ACCOUNTS", n + 1)
    assert c.post(f"{API}/accounts", headers=h, json={"name": "X1", "type": "bank"}).status_code == 201
    r = c.post(f"{API}/accounts", headers=h, json={"name": "X2", "type": "bank"})
    assert r.status_code == 422 and r.json()["detail"] == "limit_reached"
    cat = c.post(f"{API}/categories", headers=h, json={"name": "C", "kind": "expense"}).json()["id"]
    monkeypatch.setattr(categories, "MAX_SUBS", 1)
    assert c.post(f"{API}/categories/{cat}/subs", headers=h, json={"name": "s1"}).status_code == 201
    assert c.post(f"{API}/categories/{cat}/subs", headers=h, json={"name": "s2"}).status_code == 422


def test_body_size_limit(c):
    h, _, _ = _setup(c)
    r = c.patch(f"{API}/settings/last-choice", headers=h, content=b"{" + b" " * (3 * 1024 * 1024) + b"}",
                )
    assert r.status_code == 413
    # chunked, without Content-Length
    def gen():
        for _ in range(30):
            yield b" " * 100_000
    r = c.patch(f"{API}/settings/last-choice", headers={**h, "content-type": "application/json"}, content=gen())
    assert r.status_code == 413


def test_pending_list_by_date(c):
    h, acc, ex = _setup(c)
    mk = today_str()[:7]
    make_plan(c, h)
    for d in ("05", "01", "03"):
        if f"{mk}-{d}" <= today_str():
            c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": f"{mk}-{d}",
                                                           "acc": acc, "cat": ex, "oneoff": True})
    p = c.get(f"{API}/plans/{mk}/pending", headers=h)
    if p.status_code == 200:
        ds = [x["date"] for x in p.json()]
        assert ds == sorted(ds)


def test_entry_of_hidden_item_says_so(c):
    from tests.conftest import onboard
    a = register(c, email="ih@hisab.dev"); h = auth(a); hu = auth(a, onboard(c, a))
    acc = c.get(f"{API}/accounts", headers=h).json()[0]["id"]
    p = make_plan(c, h, items=[{"name": "Gift", "E": 1000, "type": "occasional"}])
    it = p["items"][0]["id"]
    t = c.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": today_str(), "acc": acc, "item_id": it}).json()
    assert t["item_hidden"] is False
    assert c.put(f"{API}/plans/{today_str()[:7]}/items/{it}", headers=hu, json={"hidden": True, "enc_name": "x"}).status_code == 200
    rows = c.get(f"{API}/transactions?inc_hidden=true", headers=hu).json()
    assert [r["item_hidden"] for r in rows if r["id"] == t["id"]] == [True]
    assert all(r["id"] != t["id"] for r in c.get(f"{API}/transactions", headers=h).json())


def test_same_day_shares_newest_first(c):
    a = register(c, email="shr@hisab.dev"); h = auth(a)
    for pages in (2, 6, 3):
        r = c.post(f"{API}/contacts/share", headers=h, json={"name": "Ravi", "phone": "9876543210", "period": "Dec 2026", "pages": pages})
        assert r.status_code == 200, r.text
    hist = r.json()["history"]
    assert [x["pages"] for x in hist] == [3, 6, 2]
    assert [x["pages"] for x in c.get(f"{API}/contacts", headers=h).json()[0]["history"]] == [3, 6, 2]


def test_preview_counts_a_hidden_item_only_while_shown(c):
    from tests.conftest import onboard
    a = register(c, email="pvh@hisab.dev"); h = auth(a); hu = auth(a, onboard(c, a))
    acc = c.get(f"{API}/accounts", headers=h).json()[0]["id"]
    p = make_plan(c, h, items=[{"name": "Gift", "E": 5000, "type": "occasional"}])
    it = p["items"][0]["id"]
    assert c.put(f"{API}/plans/{today_str()[:7]}/items/{it}", headers=hu,
                 json={"hidden": True, "name": "Hidden item", "enc_name": "Y2lwaGVy"}).status_code == 200
    body = {"type": "expense", "amt": 100, "date": today_str(), "acc": acc, "item_id": it}
    assert c.post(f"{API}/transactions/preview", headers=h, json=body).json()["items"] == []
    items = c.post(f"{API}/transactions/preview", headers=hu, json=body).json()["items"]
    assert len(items) == 1 and items[0]["enc_name"] == "Y2lwaGVy"
    assert items[0]["before"]["remaining"] - items[0]["after"]["remaining"] == 100
