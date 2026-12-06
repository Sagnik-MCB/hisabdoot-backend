"""Sprint 4 HIS-38 (ES-03 alerts), HIS-39 (ES-04 exceeded records), HIS-41 (ES-08 close)."""
from app.services.calc import add_month, today_str
from tests.conftest import auth, make_plan, register

API = "/api/v1"


def _user(client):
    h = auth(register(client))
    accs = {a["name"]: a for a in client.get(f"{API}/accounts", headers=h).json()}
    return h, accs["Cash"]["id"]


def _spend(client, h, cash, item_id, amt, date=None):
    r = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": amt, "date": date or today_str(), "acc": cash, "item_id": item_id})
    assert r.status_code == 201, r.text
    return r.json()


def _levels(client, h, mk):
    return [a["level"] for a in client.get(f"{API}/plans/{mk}", headers=h).json()["alerts"]]


def test_each_level_alerts_once(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    shop = make_plan(client, h, mk, [{"name": "Shop", "E": 10000, "type": "occasional"}],
                     M=100000)["items"][0]["id"]
    assert _spend(client, h, cash, shop, 5000)["new_alerts"] == []          # 50%: Safe
    t = _spend(client, h, cash, shop, 2500)                                   # 75%
    assert [a["level"] for a in t["new_alerts"]] == ["Watch"]
    assert _spend(client, h, cash, shop, 100)["new_alerts"] == []            # still Watch: once
    assert [a["level"] for a in _spend(client, h, cash, shop, 1500)["new_alerts"]] == ["Critical"]
    t = _spend(client, h, cash, shop, 2000)                                   # 111%: Exceeded
    assert [a["level"] for a in t["new_alerts"]] == ["Exceeded"]
    _spend(client, h, cash, shop, 500)
    assert _levels(client, h, mk) == ["Watch", "Critical", "Exceeded"]
    p = client.get(f"{API}/plans/{mk}", headers=h).json()
    ex = next(a for a in p["alerts"] if a["level"] == "Exceeded")
    assert ex["item_name"] == "Shop" and ex["amt"] == -1600                  # pending −₹16


def test_most_severe_level_only(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    shop = make_plan(client, h, mk, [{"name": "Shop", "E": 10000, "type": "occasional"}],
                     M=100000)["items"][0]["id"]
    assert [a["level"] for a in _spend(client, h, cash, shop, 12000)["new_alerts"]] == ["Exceeded"]
    assert _levels(client, h, mk) == ["Exceeded"]


def test_alerts_marked_read(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    shop = make_plan(client, h, mk, [{"name": "Shop", "E": 10000, "type": "occasional"}],
                     M=100000)["items"][0]["id"]
    _spend(client, h, cash, shop, 8000)
    ids = [a["id"] for a in client.get(f"{API}/plans/{mk}", headers=h).json()["alerts"]]
    assert client.post(f"{API}/plans/{mk}/alerts/read", headers=h,
                       json={"ids": ids + ["nope"]}).json() == {"read": 1}
    assert all(a["read"] for a in client.get(f"{API}/plans/{mk}", headers=h).json()["alerts"])


def test_exceeded_record_stays_and_is_marked_corrected(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    shop = make_plan(client, h, mk, [{"name": "Shop", "E": 10000, "type": "occasional"}],
                     M=100000)["items"][0]["id"]
    _spend(client, h, cash, shop, 9000)
    big = _spend(client, h, cash, shop, 3000)
    ex = client.get(f"{API}/plans/{mk}", headers=h).json()["exceeded"]
    assert [(e["name"], e["over"], e["now_over"], e["corrected"]) for e in ex] == [("Shop", 2000, 2000, False)]
    client.delete(f"{API}/transactions/{big['id']}", headers=h)
    ex = client.get(f"{API}/plans/{mk}", headers=h).json()["exceeded"]
    assert [(e["over"], e["now_over"], e["corrected"]) for e in ex] == [(2000, 0, True)]


def test_unplanned_spending_is_not_an_exceeded_item(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    make_plan(client, h, mk, [{"name": "Shop", "E": 100}], M=100000)
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 5000, "date": today_str(), "acc": cash})
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["exceeded"] == []


def _close(client, h, mk):
    p = client.get(f"{API}/plans/{mk}", headers=h).json()
    for it in p["items"]:
        if not it["done"]:
            client.post(f"{API}/plans/{mk}/items/{it['id']}/toggle-done", headers=h)
    pend = client.get(f"{API}/plans/{mk}/pending", headers=h).json()
    client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": [x["key"] for x in pend]})
    return client.post(f"{API}/plans/{mk}/close", headers=h)


def test_current_month_cannot_close(client):
    h, _ = _user(client)
    mk = today_str()[:7]
    make_plan(client, h, mk, [{"name": "Food", "E": 100}])
    r = _close(client, h, mk)
    assert r.status_code == 409 and r.json() == {"detail": "month_not_ended", "month": mk}


def test_at04_record_survives_close_and_backdated_entry_updates_closed_month(client):
    h, cash = _user(client)
    mk = today_str()[:7]
    prev = add_month(mk, -1)
    shop = make_plan(client, h, prev, [{"name": "Shop", "E": 10000, "type": "occasional"}],
                     M=100000)["items"][0]["id"]
    _spend(client, h, cash, shop, 12000, f"{prev}-05")
    c = _close(client, h, prev)
    assert c.status_code == 200
    closed = c.json()
    assert [(e["name"], e["date"], e["over"]) for e in closed["exceeded"]] == [("Shop", today_str(), 2000)]
    assert closed["closed_actual"] == 12000 and closed["closed_end_es"] == 100000 - 12000
    # this month: plan from the balance after last month's spending
    cur = make_plan(client, h, mk, [{"name": "Food", "E": 1000}])
    # a backdated entry into the closed month
    _spend(client, h, cash, shop, 500, f"{prev}-20")
    p = client.get(f"{API}/plans/{prev}", headers=h).json()
    assert p["closed_actual"] == 12500 and p["exceeded"][0]["over"] == 2500
    assert [a["id"] for a in p["alerts"]] == [a["id"] for a in closed["alerts"]]   # no new alerts
    pend = client.get(f"{API}/plans/{prev}/pending", headers=h).json()
    assert [(x["amt"], x["cause"]) for x in pend] == [(-500, "New spending on a completed item")]
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["approved_es"] == cur["approved_es"]
    client.post(f"{API}/plans/{prev}/approve", headers=h, json={"keys": [pend[0]["key"]]})
    assert client.get(f"{API}/plans/{prev}", headers=h).json()["closed_end_es"] == 100000 - 12500
