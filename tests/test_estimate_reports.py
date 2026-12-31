"""31 Dec 2026: filter by estimate (Entries and Reports), the estimate breakdown, and All spends
(every expense, 10 to a page in the file)."""
from app.services.calc import today_str
from tests.conftest import auth, make_plan, register

API = "/api/v1"
TD = today_str()


def _setup(client):
    h = auth(register(client))
    plan = make_plan(client, h, M=100000, items=[
        {"name": "Food", "E": 30000, "type": "occasional"},
        {"name": "Travel", "E": 20000, "type": "occasional"},
    ])
    ids = {i["name"]: i["id"] for i in plan["items"]}
    accs = {a["name"]: a["id"] for a in client.get(f"{API}/accounts", headers=h).json()}
    cats = client.get(f"{API}/categories", headers=h).json()
    exp = next(c for c in cats if c["kind"] == "expense")["id"]
    return h, ids, accs["Cash"], exp


def _tx(client, h, **kw):
    r = client.post(f"{API}/transactions", headers=h,
                    json={"type": "expense", "amt": 1000, "date": TD, **kw})
    assert r.status_code == 201, r.text


def _data(client, h, **kw):
    r = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": TD, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _fill(client, h, ids, cash, exp):
    _tx(client, h, acc=cash, cat=exp, item_id=ids["Food"], amt=5000)
    _tx(client, h, acc=cash, cat=exp, item_id=ids["Food"], amt=2000)
    _tx(client, h, acc=cash, cat=exp, item_id=ids["Travel"], amt=3000)
    _tx(client, h, acc=cash, cat=exp, amt=700)                      # Unplanned


def test_entries_filter_by_estimate_and_unplanned(client):
    h, ids, cash, exp = _setup(client)
    _fill(client, h, ids, cash, exp)
    amts = lambda q: sorted(t["amt"] for t in client.get(f"{API}/transactions?item_id={q}", headers=h).json())
    assert amts(ids["Food"]) == [2000, 5000]
    assert amts(f"{ids['Food']},{ids['Travel']}") == [2000, 3000, 5000]
    assert amts("none") == [700]
    assert amts(f"none,{ids['Travel']}") == [700, 3000]


def test_report_estimate_breakdown_choices_and_filter(client):
    h, ids, cash, exp = _setup(client)
    _fill(client, h, ids, cash, exp)
    d = _data(client, h)
    assert [(r["k"], r["v"], r["id"]) for r in d["items"]] == [
        ("Food", [7000], ids["Food"]), ("Travel", [3000], ids["Travel"]), ("Unplanned", [700], "none")]
    assert d["estimates"] == [{"k": "Food", "id": ids["Food"]}, {"k": "Travel", "id": ids["Travel"]},
                              {"k": "Unplanned", "id": "none"}]
    f = _data(client, h, item=ids["Food"])
    assert f["exp"] == 7000 and f["filter_label"] == "Food" and len(f["top"]) == 2
    assert [r["k"] for r in f["budget"]] == ["Food"] and f["es"] is None
    assert len(f["estimates"]) == 3                                   # choices stay the same
    u = _data(client, h, item="none")
    assert u["exp"] == 700 and u["filter_label"] == "Unplanned"
    html = client.post(f"{API}/reports/html", headers=h,
                       json={"kind": "month", "date": TD, "item": ids["Travel"]}).text
    assert "Filter: Travel" in html and "Estimate share" in html and "₹30<" in html and "₹50<" not in html


def test_all_spends_every_expense_ten_to_a_page(client):
    h, ids, cash, exp = _setup(client)
    for i in range(23):
        _tx(client, h, acc=cash, cat=exp, item_id=ids["Food"], amt=100 * (i + 1))
    d = _data(client, h)
    assert len(d["top"]) == 23 and d["top"][0]["amt"] == 2300 and d["top"][0]["item"] == "Food"
    html = client.post(f"{API}/reports/html", headers=h, json={"kind": "month", "date": TD}).text
    assert "All spends" in html and "23 expenses, largest first." in html
    assert html.count('<tbody class="s') == 3 and 'id="sp2"' in html and 'id="sp3"' not in html
    one = client.post(f"{API}/reports/html", headers=h,
                      json={"kind": "month", "date": TD, "item": "none"}).text
    assert "No expenses in this period." in one


def test_all_spends_that_do_not_fit_are_counted(client, monkeypatch):
    from app.services import report as report_mod
    h, ids, cash, exp = _setup(client)
    for i in range(30):
        _tx(client, h, acc=cash, cat=exp, amt=100 + i)
    full = client.post(f"{API}/reports/html", headers=h, json={"kind": "month", "date": TD}).text
    # room for the whole file except about one page of All spends
    monkeypatch.setattr(report_mod, "MAX_REPORT_BYTES", len(full.encode()) + 300)
    html = client.post(f"{API}/reports/html", headers=h, json={"kind": "month", "date": TD}).text
    assert "30 expenses, largest first." in html and "smaller expenses are not shown here" in html
    assert "earlier entries are not shown" not in html        # Transactions keep every entry
