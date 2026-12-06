from tests.conftest import auth, make_plan, register

API = "/api/v1"


def _first(client, tok, path):
    return client.get(API + path, headers=auth(tok)).json()[0]


def _setup_user_a(client):
    a = register(client, "a@hisab.dev")
    h = auth(a)
    acc = _first(client, a, "/accounts")
    cat = next(c for c in client.get(f"{API}/categories", headers=h).json() if c["kind"] == "expense")
    plan = make_plan(client, h, "2026-12", [{"name": "Food", "E": 300000}], M=1000000)
    item = plan["items"][0]
    txn = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 1000, "date": "2026-12-02", "acc": acc["id"],
        "cat": cat["id"], "item_id": item["id"]}).json()
    contact = client.post(f"{API}/contacts", headers=h, json={"name": "Maa", "phone": "9876543210"}).json()
    return a, acc, cat, plan, item, txn, contact


def test_user_b_cannot_see_or_touch_user_a(client):
    a, acc, cat, plan, item, txn, contact = _setup_user_a(client)
    b = register(client, "b@hisab.dev")
    hb = auth(b)

    # lists are empty / only B's own seeded rows
    assert client.get(f"{API}/transactions", headers=hb).json() == []
    assert client.get(f"{API}/plans", headers=hb).json() == []
    assert client.get(f"{API}/contacts", headers=hb).json() == []
    b_accs = client.get(f"{API}/accounts", headers=hb).json()
    assert acc["id"] not in {x["id"] for x in b_accs} and len(b_accs) == 5

    # direct access by id -> 404 (never 403)
    assert client.get(f"{API}/transactions/{txn['id']}", headers=hb).status_code == 404
    assert client.put(f"{API}/transactions/{txn['id']}", headers=hb, json={"amt": 1}).status_code == 404
    assert client.delete(f"{API}/transactions/{txn['id']}", headers=hb).status_code == 404
    assert client.put(f"{API}/accounts/{acc['id']}", headers=hb, json={"name": "x"}).status_code == 404
    assert client.delete(f"{API}/accounts/{acc['id']}", headers=hb).status_code == 404
    assert client.get(f"{API}/plans/2026-12", headers=hb).status_code == 404
    assert client.put(f"{API}/plans/2026-12/items/{item['id']}", headers=hb, json={"E": 1}).status_code == 404
    assert client.put(f"{API}/contacts/{contact['id']}", headers=hb, json={"name": "x"}).status_code == 404
    assert client.delete(f"{API}/contacts/{contact['id']}", headers=hb).status_code == 404
    assert client.put(f"{API}/categories/{cat['id']}", headers=hb, json={"name": "x"}).status_code == 404

    # B cannot reference A's ids (B's own plan exists, so only the reference check fails)
    make_plan(client, hb, "2026-12")
    b_acc = b_accs[0]["id"]
    r = client.post(f"{API}/transactions", headers=hb, json={
        "type": "expense", "amt": 100, "date": "2026-12-02", "acc": acc["id"]})
    assert r.status_code == 404 and r.json()["detail"] == "acc_not_found"
    r = client.post(f"{API}/transactions", headers=hb, json={
        "type": "expense", "amt": 100, "date": "2026-12-02", "acc": b_acc, "item_id": item["id"]})
    assert r.status_code == 404 and r.json()["detail"] == "item_id_not_found"
    r = client.post(f"{API}/transactions", headers=hb, json={
        "type": "expense", "amt": 100, "date": "2026-12-02", "acc": b_acc, "cat": cat["id"]})
    assert r.status_code == 404
    r = client.post(f"{API}/recurring", headers=hb, json={
        "type": "expense", "name": "x", "amt": 1, "start": "2026-12-01", "cat": cat["id"], "acc": b_acc})
    assert r.status_code == 404

    # B has its own plan for the same month (unique per user): a second one is refused
    r = client.post(f"{API}/plans", headers=hb, json={"month_key": "2026-12", "M": 0, "items": []})
    assert r.status_code == 409 and r.json()["detail"] == "plan_exists"
    # A's data untouched
    ha = auth(a)
    assert client.get(f"{API}/transactions/{txn['id']}", headers=ha).json()["amt"] == 1000
    assert client.get(f"{API}/plans/2026-12", headers=ha).json()["M"] == 1000000


def test_create_plan_marks_only_own_pre_plan(client, db):
    from app.core.security import new_id
    from app.models import Transaction, User
    a = register(client, "a@hisab.dev")
    b = register(client, "b@hisab.dev")
    acc_b = _first(client, b, "/accounts")["id"]
    # entries need a plan now (decision 05 Dec 2026); a legacy row stands in for B's old entry
    r = client.post(f"{API}/transactions", headers=auth(b), json={
        "type": "expense", "amt": 100, "date": "2026-12-02", "acc": acc_b})
    assert r.status_code == 422 and r.json()["detail"] == "no_plan_for_month"
    uid_b = db.query(User).filter(User.email == "b@hisab.dev").one().id
    tid = new_id()
    db.add(Transaction(id=tid, user_id=uid_b, type="expense", amt=100, date="2026-12-02", time="10:00",
                       acc=acc_b, note="", tags=[], hidden=False, oneoff=False, pre_plan=False))
    db.commit()
    make_plan(client, auth(a), "2026-12")
    assert client.get(f"{API}/transactions/{tid}", headers=auth(b)).json()["pre_plan"] is False


def test_new_user_gets_uuid_seed(client):
    a = register(client, "a@hisab.dev")
    b = register(client, "b@hisab.dev")
    ca = client.get(f"{API}/categories", headers=auth(a)).json()
    cb = client.get(f"{API}/categories", headers=auth(b)).json()
    assert len(ca) == len(cb) == 28
    assert not ({c["id"] for c in ca} & {c["id"] for c in cb})
    assert all(len(c["id"]) == 32 for c in cb)
    types = sorted(x["type"] for x in client.get(f"{API}/accounts", headers=auth(b)).json())
    assert types == ["bank", "card", "cash", "upi", "wallet"]
    s = client.get(f"{API}/settings", headers=auth(b)).json()
    assert s["onboarded"] is False and s["has_password"] is False
