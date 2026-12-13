"""Sprint 2 (HIS-21..HIS-27): entry rules, transfers, categories, undo and search."""
from app.services.calc import add_days, add_month, today_str
from app.services.seed import DEFAULT_CATEGORIES
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client, plan=True):
    t = register(client)
    h = auth(t)
    if plan:
        make_plan(client, h)   # entries need this month's plan (decision 05 Dec 2026)
    accs = {a["name"]: a["id"] for a in client.get(f"{API}/accounts", headers=h).json()}
    cats = client.get(f"{API}/categories", headers=h).json()
    exp = next(c for c in cats if c["kind"] == "expense")
    inc = next(c for c in cats if c["kind"] == "income")
    return t, h, accs, exp, inc


def _tx(client, h, **kw):
    body = {"type": "expense", "amt": 1000, "date": today_str(), **kw}
    return client.post(f"{API}/transactions", headers=h, json=body)


# ── HIS-22 / HIS-23: validation ──────────────────────────────────────────────

def test_amount_date_time_type_rules(client):
    _, h, accs, exp, inc = _setup(client)
    cash = accs["Cash"]
    for amt in (0, -100):
        assert _tx(client, h, acc=cash, amt=amt).status_code == 422          # EN-02: above zero
    assert _tx(client, h, acc=cash, amt=10.5).status_code == 422             # whole paise
    assert _tx(client, h, acc=cash, amt=10_000_000_001).status_code == 422
    assert _tx(client, h, acc=cash, type="gift").status_code == 422
    assert _tx(client, h, acc=cash, date="2026-13-01").status_code == 422
    assert _tx(client, h, acc=cash, date="5/12/2026").status_code == 422
    assert _tx(client, h, acc=cash, time="25:00").status_code == 422
    r = _tx(client, h, acc=cash, date="2025-01-15")                          # no plan that month
    assert r.status_code == 422 and r.json() == {"detail": "no_plan_for_month", "month": "2025-01"}
    make_plan(client, h, "2025-01")
    future = _tx(client, h, acc=cash, date=add_days(today_str(), 1))
    assert future.status_code == 422 and future.json()["detail"] == "future_date"
    old = _tx(client, h, acc=cash, date="2025-01-15", time="08:30", cat=exp["id"])  # backdating
    assert old.status_code == 201 and old.json()["time"] == "08:30"
    r = _tx(client, h, acc=cash, cat=inc["id"])                              # income cat on expense
    assert r.status_code == 422 and r.json()["detail"] == "cat_kind_mismatch"


def test_sub_must_belong_to_cat(client):
    _, h, accs, exp, _ = _setup(client)
    sub = client.post(f"{API}/categories/{exp['id']}/subs", headers=h, json={"name": "Tea"}).json()
    assert _tx(client, h, acc=accs["Cash"], sub=sub["id"]).json()["detail"] == "sub_without_cat"
    ok = _tx(client, h, acc=accs["Cash"], cat=exp["id"], sub=sub["id"])
    assert ok.status_code == 201


def test_item_must_be_in_the_entry_month(client):
    _, h, accs, _, _ = _setup(client, plan=False)
    mk = today_str()[:7]
    prev = add_month(mk, -1)
    plan = make_plan(client, h, mk, [{"name": "Food", "E": 3000}], M=100000)
    item = plan["items"][0]["id"]
    r = _tx(client, h, acc=accs["Cash"], item_id=item, date=f"{prev}-10")
    assert r.status_code == 422 and r.json()["detail"] == "item_not_in_month"
    assert _tx(client, h, acc=accs["Cash"], item_id=item).status_code == 201
    inc = _tx(client, h, acc=accs["Cash"], type="income", item_id=item).json()
    assert inc["item_id"] == item   # income may be linked to an item (decision 13 Dec 2026)
    r = _tx(client, h, acc=accs["Cash"], type="income", item_id=item, date=f"{prev}-10")
    assert r.status_code == 422 and r.json()["detail"] == "item_not_in_month"


def test_backdate_into_closed_month(client):
    _, h, accs, _, _ = _setup(client, plan=False)
    prev = add_month(today_str()[:7], -1)
    food = make_plan(client, h, prev, [{"name": "Food", "E": 3000}], M=100000)["items"][0]
    client.post(f"{API}/plans/{prev}/items/{food['id']}/toggle-done", headers=h)
    client.post(f"{API}/plans/{prev}/approve", headers=h, json={"keys": [f"i:{food['id']}"]})
    assert client.post(f"{API}/plans/{prev}/close", headers=h).status_code == 200
    r = _tx(client, h, acc=accs["Cash"], date=f"{prev}-05", amt=500)        # decision 30 Nov
    assert r.status_code == 201
    pend = client.get(f"{API}/plans/{prev}/pending", headers=h).json()
    assert [p["amt"] for p in pend] == [-500] and pend[0]["cause"] == "Unplanned expense"


def test_edit_moves_month_and_clears_refs(client):
    _, h, accs, exp, _ = _setup(client, plan=False)
    mk = today_str()[:7]
    plan = make_plan(client, h, mk, [{"name": "Food", "E": 3000}], M=100000)
    item = plan["items"][0]["id"]
    sub = client.post(f"{API}/categories/{exp['id']}/subs", headers=h, json={"name": "Tea"}).json()
    t = _tx(client, h, acc=accs["Cash"], cat=exp["id"], sub=sub["id"], item_id=item, amt=4000).json()
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["items"][0]["status"] == "Exceeded"
    # clear category and estimate item (null clears)
    u = client.patch(f"{API}/transactions/{t['id']}", headers=h,
                     json={"cat": None, "sub": None, "item_id": None}).json()
    assert u["cat"] is None and u["sub"] is None and u["item_id"] is None
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["items"][0]["spent"] == 0
    # moving to last month with the item linked is refused
    client.patch(f"{API}/transactions/{t['id']}", headers=h, json={"item_id": item})
    r = client.patch(f"{API}/transactions/{t['id']}", headers=h,
                     json={"date": f"{add_month(mk, -1)}-03"})
    assert r.status_code == 422 and r.json()["detail"] == "item_not_in_month"
    # a new category drops the old subcategory
    t2 = _tx(client, h, acc=accs["Cash"], cat=exp["id"], sub=sub["id"]).json()
    other = next(c for c in client.get(f"{API}/categories", headers=h).json()
                 if c["kind"] == "expense" and c["id"] != exp["id"])
    assert client.patch(f"{API}/transactions/{t2['id']}", headers=h,
                        json={"cat": other["id"]}).json()["sub"] is None


# ── HIS-25: transfers (AT-01) ────────────────────────────────────────────────

def test_at01_transfer(client):
    _, h, accs, exp, _ = _setup(client, plan=False)
    bank, cash = accs["Bank"], accs["Cash"]
    mk = today_str()[:7]
    client.put(f"{API}/accounts/{bank}", headers=h, json={"opening": 500000})
    make_plan(client, h, mk, [{"name": "Food", "E": 3000}])
    es0 = client.get(f"{API}/plans/{mk}", headers=h).json()["formula_es"]
    rep0 = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": today_str()}).json()

    assert _tx(client, h, type="transfer", acc=bank).json()["detail"] == "to_acc_required"
    assert _tx(client, h, type="transfer", acc=bank, to_acc=bank).json()["detail"] == "transfer_same_account"
    t = _tx(client, h, type="transfer", acc=bank, to_acc=cash, amt=100000, cat=exp["id"])
    assert t.status_code == 201 and t.json()["cat"] is None   # no category on a transfer

    bal = {a["id"]: a["balance"] for a in client.get(f"{API}/accounts", headers=h).json()}
    assert bal[bank] == 400000 and bal[cash] == 100000
    p = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert p["formula_es"] == es0 and p["pending_count"] == 0
    rep = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": today_str()}).json()
    assert (rep["inc"], rep["exp"]) == (rep0["inc"], rep0["exp"])
    # editing a transfer into an expense drops to_acc
    e = client.patch(f"{API}/transactions/{t.json()['id']}", headers=h, json={"type": "expense"}).json()
    assert e["to_acc"] is None


# ── HIS-21: categories ───────────────────────────────────────────────────────

def test_default_categories(client):
    _, h, _, _, _ = _setup(client)
    cats = client.get(f"{API}/categories", headers=h).json()
    exp = [c["name"] for c in cats if c["kind"] == "expense"]
    inc = [c["name"] for c in cats if c["kind"] == "income"]
    assert len(exp) == 26 and inc == ["Salary", "Others"]
    assert exp == [n for n, _, k in DEFAULT_CATEGORIES if k == "expense"]


def test_category_crud_and_delete_rules(client):
    t, h, accs, _, _ = _setup(client)
    r = client.post(f"{API}/categories", headers=h, json={"name": "  Tea  ", "icon": "☕", "kind": "expense"})
    assert r.status_code == 201
    tea = r.json()
    assert tea["name"] == "Tea" and tea["in_use"] is False and tea["sub_count"] == 0
    assert client.post(f"{API}/categories", headers=h, json={"name": "tea", "kind": "expense"}).status_code == 409
    assert client.post(f"{API}/categories", headers=h, json={"name": "Tea", "kind": "income"}).status_code == 201
    assert client.post(f"{API}/categories", headers=h, json={"name": " ", "kind": "expense"}).status_code == 422
    assert client.post(f"{API}/categories", headers=h, json={"name": "x" * 41}).status_code == 422
    assert client.post(f"{API}/categories", headers=h, json={"name": "Y", "kind": "transfer"}).status_code == 422
    # rename + icon change
    u = client.put(f"{API}/categories/{tea['id']}", headers=h, json={"name": "Chai", "icon": "🫖"}).json()
    assert (u["name"], u["icon"]) == ("Chai", "🫖")
    # subcategory add / rename / icon
    sub = client.post(f"{API}/categories/{tea['id']}/subs", headers=h, json={"name": "Office", "icon": "🏢"}).json()
    assert client.post(f"{API}/categories/{tea['id']}/subs", headers=h, json={"name": "office"}).status_code == 409
    s2 = client.patch(f"{API}/categories/{tea['id']}/subs/{sub['id']}", headers=h, json={"icon": "🍵"}).json()
    assert s2["icon"] == "🍵" and s2["name"] == "Office"
    # has a subcategory -> blocked
    d = client.delete(f"{API}/categories/{tea['id']}", headers=h)
    assert d.status_code == 409 and d.json()["detail"] == "category_has_subs"
    # entry in the sub -> sub delete blocked
    tx = _tx(client, h, acc=accs["Cash"], cat=tea["id"], sub=sub["id"]).json()
    d = client.delete(f"{API}/categories/{tea['id']}/subs/{sub['id']}", headers=h)
    assert d.status_code == 409 and d.json()["detail"] == "subcategory_in_use"
    # kind change while in use -> blocked
    assert client.put(f"{API}/categories/{tea['id']}", headers=h, json={"kind": "income"}).status_code == 409
    # move the entry out, delete sub, then category with only a HIDDEN entry -> still blocked
    client.patch(f"{API}/transactions/{tx['id']}", headers=h, json={"sub": None})
    assert client.delete(f"{API}/categories/{tea['id']}/subs/{sub['id']}", headers=h).status_code == 204
    unlock = onboard(client, t)
    client.patch(f"{API}/transactions/{tx['id']}", headers=auth(t, unlock), json={"hidden": True})
    row = next(c for c in client.get(f"{API}/categories", headers=h).json() if c["id"] == tea["id"])
    assert row["in_use"] is True and row["txn_count"] == 0   # HD-04: hidden entry not counted
    d = client.delete(f"{API}/categories/{tea['id']}", headers=h)
    assert d.status_code == 409 and d.json() == {"detail": "category_in_use", "entries": 0}
    # recurring entries were removed from the app (07 Dec 2026): an old one no longer blocks,
    # it goes with the category
    client.delete(f"{API}/transactions/{tx['id']}", headers=auth(t, unlock))
    rec = client.post(f"{API}/recurring", headers=h, json={
        "type": "expense", "name": "x", "amt": 100, "freq": "monthly", "start": today_str(),
        "cat": tea["id"], "acc": accs["Cash"]}).json()
    assert client.delete(f"{API}/categories/{tea['id']}", headers=h).status_code == 204
    assert all(r["id"] != rec["id"] for r in client.get(f"{API}/recurring", headers=h).json())


# ── HIS-26: delete + undo (AT-05) ────────────────────────────────────────────

def test_delete_undo_restores_same_id_and_pending(client):
    _, h, accs, _, _ = _setup(client, plan=False)
    mk = today_str()[:7]
    plan = make_plan(client, h, mk, [{"name": "Food", "E": 3000}], M=100000)
    item = plan["items"][0]["id"]
    t = _tx(client, h, acc=accs["Cash"], item_id=item, amt=4000).json()   # 1000 over
    pend = client.get(f"{API}/plans/{mk}/pending", headers=h).json()
    assert [p["amt"] for p in pend] == [-1000]

    # pending change withdrawn on delete, back on undo
    assert client.delete(f"{API}/transactions/{t['id']}", headers=h).status_code == 204
    assert client.get(f"{API}/plans/{mk}/pending", headers=h).json() == []
    r = client.post(f"{API}/transactions/{t['id']}/restore", headers=h)
    assert r.status_code == 200 and r.json()["id"] == t["id"] and r.json()["amt"] == 4000
    assert [p["amt"] for p in client.get(f"{API}/plans/{mk}/pending", headers=h).json()] == [-1000]
    assert client.post(f"{API}/transactions/{t['id']}/restore", headers=h).status_code == 404

    # approved change -> delete creates a reversal; undo withdraws the reversal
    client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": [f"i:{item}"]})
    client.delete(f"{API}/transactions/{t['id']}", headers=h)
    rev = client.get(f"{API}/plans/{mk}/pending", headers=h).json()
    assert [p["amt"] for p in rev] == [1000] and rev[0]["cause"].startswith("Reversal")
    client.post(f"{API}/transactions/{t['id']}/restore", headers=h)
    assert client.get(f"{API}/plans/{mk}/pending", headers=h).json() == []
    # ES-04: the exceeded record stays stored
    assert len(client.get(f"{API}/plans/{mk}", headers=h).json()["exceeded"]) == 1


def test_restore_rules(client):
    t, h, accs, _, _ = _setup(client)
    acc = client.post(f"{API}/accounts", headers=h, json={"name": "Temp", "type": "wallet"}).json()
    tx = _tx(client, h, acc=acc["id"]).json()
    client.delete(f"{API}/transactions/{tx['id']}", headers=h)
    assert client.delete(f"{API}/accounts/{acc['id']}", headers=h).status_code == 204
    r = client.post(f"{API}/transactions/{tx['id']}/restore", headers=h)
    assert r.status_code == 409 and r.json() == {"detail": "restore_ref_missing", "field": "acc"}
    # another user cannot restore my entry
    mine = _tx(client, h, acc=accs["Cash"]).json()
    client.delete(f"{API}/transactions/{mine['id']}", headers=h)
    b = register(client, email="b@hisab.dev")
    assert client.post(f"{API}/transactions/{mine['id']}/restore", headers=auth(b)).status_code == 404
    # a hidden entry needs unlock to come back
    unlock = onboard(client, t)
    hu = auth(t, unlock)
    hid = _tx(client, h, acc=accs["Cash"], hidden=True).json()
    client.delete(f"{API}/transactions/{hid['id']}", headers=hu)
    assert client.post(f"{API}/transactions/{hid['id']}/restore", headers=h).status_code == 403
    assert client.post(f"{API}/transactions/{hid['id']}/restore", headers=hu).status_code == 200


# ── HIS-27: search and filter ────────────────────────────────────────────────

def test_search_and_filters(client):
    t, h, accs, exp, inc = _setup(client)
    sub = client.post(f"{API}/categories/{exp['id']}/subs", headers=h, json={"name": "Masala Dosa"}).json()
    a = _tx(client, h, acc=accs["Cash"], cat=exp["id"], sub=sub["id"], amt=12000, note="lunch").json()
    b = _tx(client, h, acc=accs["UPI"], cat=exp["id"], amt=50000, tags=["Office", "office", " trip "]).json()
    make_plan(client, h, "2025-04")
    c = _tx(client, h, acc=accs["Bank"], type="income", cat=inc["id"], amt=900000,
            date="2025-04-01").json()
    d = _tx(client, h, type="transfer", acc=accs["Bank"], to_acc=accs["Wallet"], amt=2000).json()
    unlock = onboard(client, t)
    _tx(client, h, acc=accs["Cash"], cat=exp["id"], note="secret lunch", hidden=True)
    assert b["tags"] == ["Office", "trip"]

    def ids(**params):
        r = client.get(f"{API}/transactions", headers=h, params=params)
        assert r.status_code == 200
        return {x["id"] for x in r.json()}

    assert ids(text="LUNCH") == {a["id"]}                  # note, case-insensitive; hidden excluded
    assert ids(text=exp["name"][:4].lower()) == {a["id"], b["id"]}   # category name
    assert ids(text="dosa") == {a["id"]}                   # subcategory name
    assert ids(text="upi") == {b["id"]}                    # account name
    assert ids(text="wallet") == {d["id"]}                 # to-account name
    assert ids(text="trip") == {b["id"]}                   # tag text
    assert ids(tag="office") == {b["id"]}
    assert ids(min_amt=12000, max_amt=50000) == {a["id"], b["id"]}
    assert ids(from_date="2025-01-01", to_date="2025-12-31") == {c["id"]}
    assert ids(sub=sub["id"]) == {a["id"]}
    assert ids(acc=accs["Bank"]) == {c["id"], d["id"]}
    assert ids(item_id="nope") == set()
    assert ids(type="expense", acc=accs["Cash"], text="lunch") == {a["id"]}   # combined
    assert len(ids()) == 4
    hu = auth(t, unlock)
    assert len(client.get(f"{API}/transactions", headers=hu,
                          params={"inc_hidden": "true", "text": "lunch"}).json()) == 2
    r = client.get(f"{API}/transactions", headers=h, params={"limit": 2, "offset": 1})
    assert len(r.json()) == 2 and r.headers["X-Total-Count"] == "4"
