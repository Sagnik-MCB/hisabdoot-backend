"""Decision 13 Dec 2026: income can be linked to an estimate item. It counts against that
item's spending like a refund, and its saving change goes through the item's approval.
Income left unplanned is "Money added" as before."""
from app.services.calc import today_str
from tests.conftest import auth, make_plan, register

API = "/api/v1"


def _setup(client):
    h = auth(register(client))
    plan = make_plan(client, h, items=[{"name": "Food", "E": 3000, "type": "occasional"}], M=100000)
    accs = {a["name"]: a["id"] for a in client.get(f"{API}/accounts", headers=h).json()}
    cats = client.get(f"{API}/categories", headers=h).json()
    exp = next(c for c in cats if c["kind"] == "expense")["id"]
    inc = next(c for c in cats if c["kind"] == "income")["id"]
    return h, plan["items"][0]["id"], accs["Cash"], exp, inc


def _tx(client, h, **kw):
    r = client.post(f"{API}/transactions", headers=h,
                    json={"type": "expense", "amt": 1000, "date": today_str(), **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _plan(client, h):
    return client.get(f"{API}/plans/{today_str()[:7]}", headers=h).json()


def _item(client, h, iid):
    return next(i for i in _plan(client, h)["items"] if i["id"] == iid)


def _pending(client, h):
    return {p["key"]: p for p in _plan(client, h)["pending"]}


def test_income_on_item_lowers_spending(client):
    h, food, cash, exp, inc = _setup(client)
    _tx(client, h, acc=cash, cat=exp, item_id=food, amt=4000)          # 1,000 over the estimate
    assert _item(client, h, food)["spent"] == 4000
    p = _pending(client, h)
    assert p[f"i:{food}"]["amt"] == -1000
    _tx(client, h, acc=cash, cat=inc, item_id=food, type="income", amt=1500)
    it = _item(client, h, food)
    assert it["spent"] == 2500 and it["remaining"] == 500
    p = _pending(client, h)
    # back within the estimate: no change waits for the item, and no "Money added" either
    assert f"i:{food}" not in p and not any(k.startswith("t:") for k in p)


def test_income_after_overspend_is_approved_through_item(client):
    h, food, cash, exp, inc = _setup(client)
    mk = today_str()[:7]
    _tx(client, h, acc=cash, cat=exp, item_id=food, amt=4000)
    r = client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": [f"i:{food}"]})
    assert r.status_code == 200, r.text
    es0 = _plan(client, h)["approved_es"]
    _tx(client, h, acc=cash, cat=inc, item_id=food, type="income", amt=600)
    p = _pending(client, h)
    assert p[f"i:{food}"]["amt"] == 600
    assert p[f"i:{food}"]["cause"] == "Money received for this item"
    client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": [f"i:{food}"]})
    pl = _plan(client, h)
    assert pl["approved_es"] == es0 + 600 == pl["formula_es"]


def test_unplanned_income_unchanged(client):
    h, food, cash, exp, inc = _setup(client)
    t = _tx(client, h, acc=cash, cat=inc, type="income", amt=700)
    p = _pending(client, h)
    assert p[f"t:{t['id']}"]["amt"] == 700 and p[f"t:{t['id']}"]["cause"] == "Money added"
    assert _item(client, h, food)["spent"] == 0


def test_relink_income_between_unplanned_and_item(client):
    h, food, cash, exp, inc = _setup(client)
    mk = today_str()[:7]
    _tx(client, h, acc=cash, cat=exp, item_id=food, amt=5000)
    t = _tx(client, h, acc=cash, cat=inc, type="income", amt=1000)
    client.post(f"{API}/plans/{mk}/approve", headers=h,
                json={"keys": [f"i:{food}", f"t:{t['id']}"]})
    es0 = _plan(client, h)["approved_es"]
    r = client.patch(f"{API}/transactions/{t['id']}", headers=h, json={"item_id": food})
    assert r.status_code == 200, r.text
    p = _pending(client, h)
    # the 1,000 moves from "money added" to the item: net zero once both are approved
    assert p[f"t:{t['id']}"]["amt"] == -1000 and p[f"i:{food}"]["amt"] == 1000
    client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": list(p)})
    pl = _plan(client, h)
    assert pl["approved_es"] == es0 == pl["formula_es"]


def test_item_with_only_income_cannot_be_removed(client):
    h, food, cash, exp, inc = _setup(client)
    _tx(client, h, acc=cash, cat=inc, item_id=food, type="income", amt=500)
    r = client.delete(f"{API}/plans/{today_str()[:7]}/items/{food}", headers=h)
    assert r.status_code == 400
