"""Sprint 3 (HIS-29, HIS-30, HIS-35): plan setup rules and approval / close rules over the API."""
from app.services.calc import add_month, today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _user(client):
    t = register(client)
    h = auth(t)
    accs = {a["name"]: a for a in client.get(f"{API}/accounts", headers=h).json()}
    return t, h, accs


def _post_plan(client, h, M, items, mk=None):
    return client.post(f"{API}/plans", headers=h,
                       json={"month_key": mk or today_str()[:7], "M": M, "items": items})


def test_es01_item_rules(client):
    _, h, _ = _user(client)
    for bad in ({"name": "A", "E": 0}, {"name": "A", "E": -5}, {"name": "A", "E": 10.5},
                {"name": "A", "E": 100, "type": "weekly"}, {"name": "A", "E": 100, "type": "fixed"},
                {"name": "A", "E": 100, "type": "fixed", "due": 32}):
        assert _post_plan(client, h, 0, [bad]).status_code == 422, bad
    p = _post_plan(client, h, 0, [{"name": "Rent", "E": 100, "type": "fixed", "due": 5},
                                  {"name": "Food", "E": 100, "type": "daily", "due": 9}]).json()
    assert [(i["type"], i["due"]) for i in p["items"]] == [("fixed", 5), ("daily", None)]
    mk, food = p["month_key"], p["items"][1]["id"]
    assert client.patch(f"{API}/plans/{mk}/items/{food}", headers=h, json={"E": 0}).status_code == 422
    r = client.patch(f"{API}/plans/{mk}/items/{food}", headers=h, json={"type": "fixed"})
    assert r.status_code == 422 and r.json()["detail"] == "due_required"
    assert client.patch(f"{API}/plans/{mk}/items/{food}", headers=h,
                        json={"type": "fixed", "due": 3}).json()["due"] == 3


def test_es01_month_and_money_rules(client):
    _, h, accs = _user(client)
    mk = today_str()[:7]
    client.patch(f"{API}/accounts/{accs['Bank']['id']}", headers=h, json={"opening": 4000000})
    client.patch(f"{API}/accounts/{accs['Cash']['id']}", headers=h, json={"opening": 1000000})
    assert client.get(f"{API}/plans/{mk}/money-in-hand", headers=h).json()["balance"] == 5000000
    r = _post_plan(client, h, 4900000, [])
    assert r.status_code == 422 and r.json() == {"detail": "money_mismatch", "balance": 5000000}
    r = _post_plan(client, h, 5000000, [], mk=add_month(mk, 1))
    assert r.status_code == 422 and r.json()["detail"] == "future_month"
    assert _post_plan(client, h, 5000000, [{"name": "Food", "E": 4000000}]).status_code == 201
    r = _post_plan(client, h, 5000000, [])
    assert r.status_code == 409 and r.json()["detail"] == "plan_exists"
    # a past month uses the balance at its own start: later entries do not count
    prev = add_month(mk, -1)
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 1000, "date": today_str(), "acc": accs["Cash"]["id"]})
    assert client.get(f"{API}/plans/{prev}/money-in-hand", headers=h).json()["balance"] == 5000000


def test_no_entry_without_a_plan(client, db):
    _, h, accs = _user(client)
    cash = accs["Cash"]["id"]
    body = {"type": "expense", "amt": 100, "date": today_str(), "acc": cash}
    r = client.post(f"{API}/transactions", headers=h, json=body)
    assert r.status_code == 422 and r.json()["detail"] == "no_plan_for_month"
    t = client.post(f"{API}/transactions", headers=h, json={**body, "type": "transfer",
                                                           "to_acc": accs["Bank"]["id"]})
    assert t.status_code == 422                                  # transfers too
    make_plan(client, h)
    t = client.post(f"{API}/transactions", headers=h, json=body).json()
    prev = add_month(today_str()[:7], -1)
    r = client.patch(f"{API}/transactions/{t['id']}", headers=h, json={"date": f"{prev}-10"})
    assert r.status_code == 422 and r.json()["detail"] == "no_plan_for_month"
    assert client.patch(f"{API}/transactions/{t['id']}", headers=h, json={"note": "ok"}).status_code == 200
    # recurring entries wait for the month's plan
    cat = next(c for c in client.get(f"{API}/categories", headers=h).json() if c["kind"] == "expense")
    rec = client.post(f"{API}/recurring", headers=h, json={
        "type": "expense", "name": "Netflix", "amt": 500, "freq": "monthly",
        "start": f"{prev}-03", "acc": cash, "cat": cat["id"]}).json()
    # 2nd break test 09 Dec 2026: last month (no plan) waits; this month (plan saved) is posted
    first = client.post(f"{API}/recurring/post-due", headers=h).json()["posted"]
    assert first == (["Netflix"] if today_str()[8:10] >= "03" else [])
    make_plan(client, h, prev)
    posted = client.post(f"{API}/recurring/post-due", headers=h).json()["posted"]
    assert posted == ["Netflix"] and rec["id"]   # last month's, once its plan is saved
    assert client.post(f"{API}/recurring/post-due", headers=h).json()["posted"] == []


def test_money_correction_needs_approval(client):
    _, h, accs = _user(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "Food", "E": 300000}], M=1000000)
    assert p["approved_es"] == 700000
    # decision 07 Dec 2026: any amount, the accounts need not match
    r = client.patch(f"{API}/plans/{mk}", headers=h, json={"M": "1"})   # negative is allowed (3rd break test)
    assert r.status_code == 422 and r.json()["detail"] == "invalid_money"
    p = client.patch(f"{API}/plans/{mk}", headers=h, json={"M": 1200000}).json()
    assert p["approved_es"] == 700000 and p["M0"] == 1000000 and p["pending_delta"] == 200000
    pend = client.get(f"{API}/plans/{mk}/pending", headers=h).json()
    assert [(x["key"], x["cause"]) for x in pend] == [("m:plan", "Money in hand corrected")]
    a = client.post(f"{API}/plans/{mk}/approve", headers=h,
                    json={"keys": ["m:plan"], "expected": {"m:plan": 200000}}).json()
    assert a == {"approved_es": 900000, "skipped": []}


def test_approve_only_what_was_seen(client):
    _, h, accs = _user(client)
    mk = today_str()[:7]
    food = make_plan(client, h, mk, [{"name": "Food", "E": 1000}], M=100000)["items"][0]
    tx = {"type": "expense", "acc": accs["Cash"]["id"], "date": today_str(), "item_id": food["id"]}
    client.post(f"{API}/transactions", headers=h, json={**tx, "amt": 1500})
    seen = {p["key"]: p["amt"] for p in client.get(f"{API}/plans/{mk}/pending", headers=h).json()}
    client.post(f"{API}/transactions", headers=h, json={**tx, "amt": 700})   # changes after viewing
    r = client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": list(seen), "expected": seen})
    assert r.status_code == 409 and r.json()["detail"] == "pending_changed"
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["approved_es"] == 99000
    fresh = {p["key"]: p["amt"] for p in client.get(f"{API}/plans/{mk}/pending", headers=h).json()}
    r = client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": list(fresh), "expected": fresh})
    assert r.json() == {"approved_es": 97800, "skipped": []}


def test_close_needs_completed_items_and_no_pending(client):
    t, h, accs = _user(client)
    unlock = onboard(client, t)
    hu = auth(t, unlock)
    prev = add_month(today_str()[:7], -1)
    p = make_plan(client, h, prev, [{"name": "Food", "E": 3000},
                                    {"name": "", "E": 2000, "hidden": True, "enc_name": "eA=="}])
    r = client.post(f"{API}/plans/{prev}/close", headers=h)
    # HIS-43: the hidden item counts nowhere, so it does not keep the month open
    assert r.status_code == 409 and r.json() == {"detail": "items_open", "count": 1}
    full = client.get(f"{API}/plans/{prev}?inc_hidden=true", headers=hu).json()
    for it in full["items"]:
        client.post(f"{API}/plans/{prev}/items/{it['id']}/toggle-done", headers=hu)
    r = client.post(f"{API}/plans/{prev}/close", headers=h)
    # HIS-46: no hidden count is sent; the hidden item made no pending change
    assert r.status_code == 409 and r.json() == {"detail": "pending_changes", "count": 1}
    # nothing was approved by the failed close (ES-13)
    assert client.get(f"{API}/plans/{prev}", headers=h).json()["approved_es"] == p["approved_es"]
    keys = [x["key"] for x in client.get(f"{API}/plans/{prev}/pending", headers=h).json()]
    client.post(f"{API}/plans/{prev}/approve", headers=h, json={"keys": keys})
    c = client.post(f"{API}/plans/{prev}/close", headers=h)
    assert c.status_code == 200 and c.json()["closed_end_es"] == p["approved_es"] + 3000
    assert c.json()["closed_estimates"] == 3000
    assert client.post(f"{API}/plans/{prev}/close", headers=h).status_code == 409
