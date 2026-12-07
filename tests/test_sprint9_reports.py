"""Sprint 9 reports: HIS-93 drill-down ids, HIS-94 filters, HIS-96 size, HIS-108 calendar,
year-on-year and unusual spending."""
from app.core.security import new_id
from app.models.transaction import Transaction
from app.models.user import User
from app.services import report as report_mod
from app.services.calc import add_days, add_month, today_str
from tests.conftest import auth, register

API = "/api/v1"
TD = today_str()
MK = TD[:7]


def _setup(client, db):
    t = register(client)
    h = auth(t)
    accs = {a["name"]: a["id"] for a in client.get(f"{API}/accounts", headers=h).json()}
    raw = {c["name"]: c["id"] for c in client.get(f"{API}/categories", headers=h).json() if c["kind"] == "expense"}
    cats = {"Food": raw["Blinkit"], "Travel": raw["Travel Official"], **raw}
    uid = db.query(User.id).first()[0]
    return h, accs, cats, uid


def _put(db, uid, rows):
    """Entries straight into the database (past months need no plan here)."""
    base = dict(type="expense", time="13:00", note="", tags=[], hidden=False, oneoff=False, pre_plan=False)
    db.bulk_insert_mappings(Transaction, [{**base, "id": new_id(), "user_id": uid, **r} for r in rows])
    db.commit()


def _data(client, h, **kw):
    r = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": TD, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_filters_apply_to_totals_graphs_tables_and_file(client, db):
    h, accs, cats, uid = _setup(client, db)
    food, travel = cats["Food"], cats["Travel"]
    cash, bank = accs["Cash"], next(v for k, v in accs.items() if k != "Cash")
    _put(db, uid, [
        dict(amt=10_000, date=f"{MK}-01", acc=cash, cat=food, tags=["Office"]),
        dict(amt=20_000, date=f"{MK}-01", acc=bank, cat=food),
        dict(amt=40_000, date=f"{MK}-01", acc=cash, cat=travel, tags=["office"]),
    ])
    assert _data(client, h)["exp"] == 70_000
    d = _data(client, h, cat=food)
    assert d["exp"] == 30_000 and [r["k"] for r in d["cats"]] == ["Blinkit"]
    assert d["filter_label"] == "Blinkit" and len(d["transactions"]) == 2 and d["es"] is None
    d = _data(client, h, acc=cash)
    assert d["exp"] == 50_000 and [r["id"] for r in d["accts"]] == [cash]
    d = _data(client, h, tag="OFFICE")
    assert d["exp"] == 50_000 and d["filter_label"] == "#OFFICE"
    d = _data(client, h, cat=food, acc=cash, tag="office")
    assert d["exp"] == 10_000 and d["filter_label"] == "Blinkit · Cash · #office"
    assert _data(client, h, cat="", tag=" ")["exp"] == 70_000            # cleared filters
    html = client.post(f"{API}/reports/html", headers=h,
                       json={"kind": "month", "date": TD, "cat": travel}).text
    assert "Filter: Travel Official" in html and "₹400" in html and "₹100<" not in html


def test_graph_rows_carry_what_a_tap_opens(client, db):
    h, accs, cats, uid = _setup(client, db)
    _put(db, uid, [dict(amt=5_000, date=f"{MK}-01", acc=accs["Cash"], cat=cats["Food"])])
    d = _data(client, h)
    c = d["cats"][0]
    assert c["id"] == cats["Food"] and (c["a"], c["b"]) == (d["from_date"], d["to_date"])
    assert d["accts"][0]["id"] == accs["Cash"]
    day1 = d["daily"][0]
    assert day1["a"] == day1["b"] == f"{MK}-01" and day1["v"] == [5_000]
    assert d["trend"][-1]["a"] == f"{MK}-01"
    fy = client.post(f"{API}/reports/data", headers=h, json={"kind": "fy", "date": TD}).json()
    assert all(r["a"] and r["b"] and r["a"][:7] == r["b"][:7] for r in fy["daily"])


def test_calendar_top_ten_and_year_on_year(client, db):
    h, accs, cats, uid = _setup(client, db)
    cash, food = accs["Cash"], cats["Food"]
    _put(db, uid, [dict(amt=1_000 * (i + 1), date=f"{MK}-01", acc=cash, cat=food) for i in range(12)]
         + [dict(amt=7_000, date=f"{MK}-01".replace(MK[:4], str(int(MK[:4]) - 1), 1), acc=cash, cat=food)])
    d = _data(client, h)
    assert d["calendar"] == [{"d": f"{MK}-01", "v": 78_000}]
    assert len(d["top"]) == 10 and d["top"][0]["amt"] == 12_000 and d["top"][0]["id"]
    assert d["yoy"]["exp"] == 7_000 and d["yoy"]["cats"][0] == {"k": "Blinkit", "id": food, "now": 78_000, "prev": 7_000}
    html = client.post(f"{API}/reports/html", headers=h, json={"kind": "month", "date": TD}).text
    assert "Calendar" in html and "Compared with last year" in html and "Top spends" in html


def test_unusual_spending_rule(client, db):
    h, accs, cats, uid = _setup(client, db)
    cash, food, travel = accs["Cash"], cats["Food"], cats["Travel"]
    base = []
    for m in (1, 2, 3):   # three earlier months: ₹300 a month on Food, entries of ₹100
        mk = add_month(MK, -m)
        base += [dict(amt=10_000, date=f"{mk}-0{i + 1}", acc=cash, cat=food) for i in range(3)]
        base += [dict(amt=10_000, date=f"{mk}-05", acc=cash, cat=travel)]
    _put(db, uid, base)
    # this month: Food far above its average, Travel only a little
    _put(db, uid, [dict(amt=70_000, date=f"{MK}-01", acc=cash, cat=food),
                   dict(amt=70_000, date=f"{MK}-01", acc=cash, cat=food),
                   dict(amt=12_000, date=f"{MK}-01", acc=cash, cat=travel)])
    d = _data(client, h)
    kinds = {(u["kind"], u["k"]) for u in d["unusual"]}
    assert ("category", "Blinkit") in kinds and ("category", "Travel Official") not in kinds
    assert ("entry", "Blinkit") in kinds          # ₹700 is 7x the usual ₹100 entry, ₹600 more
    small = _data(client, h, cat=travel)
    assert small["unusual"] == []


def test_one_year_report_stays_under_5_mb(client, db):
    h, accs, cats, uid = _setup(client, db)
    acc_ids, cat_ids = list(accs.values()), list(set(cats.values()))
    note = "Weekly groceries from the market near home, paid in cash " * 3
    _put(db, uid, [dict(amt=100 + i, date=add_days(TD, -(i % 365)), acc=acc_ids[i % len(acc_ids)],
                        cat=cat_ids[i % len(cat_ids)], note=note, tags=["home"]) for i in range(20_000)])
    r = client.post(f"{API}/reports/html", headers=h, json={"kind": "custom", "from_date": add_days(TD, -364),
                                                            "to_date": TD})
    assert r.status_code == 200
    size = len(r.content)
    print(f"\none-year report with 20,000 entries: {size / 1e6:.2f} MB")
    assert size < 5_000_000
    assert "earlier entries are not shown" not in r.text   # all 20,000 fit


def test_entries_that_do_not_fit_are_counted(client, db, monkeypatch):
    h, accs, cats, uid = _setup(client, db)
    _put(db, uid, [dict(amt=100 + i, date=add_days(TD, -i), acc=accs["Cash"], cat=cats["Food"])
                   for i in range(25)])
    monkeypatch.setattr(report_mod, "MAX_REPORT_BYTES", 0)
    r = client.post(f"{API}/reports/html", headers=h, json={"kind": "custom", "from_date": add_days(TD, -40),
                                                            "to_date": TD})
    assert "25 earlier entries are not shown" in r.text



def test_report_money_in_hand(client, db):
    """Phone testing 07 Dec 2026: Reports shows money in hand (start of the period), not income."""
    h, accs, cats, uid = _setup(client, db)
    acc = next(iter(accs.values()))
    before = _data(client, h)["mih"]
    prev = add_days(f"{MK}-01", -1)
    _put(db, uid, [
        {"type": "income", "amt": 100_000, "date": prev, "acc": acc},          # counts: before the period
        {"type": "income", "amt": 50_000, "date": f"{MK}-01", "acc": acc},     # inside the period: not money in hand
    ])
    d = _data(client, h)
    assert d["mih"] == before + 100_000
    assert d["inc"] == 50_000
    assert _data(client, h, acc=acc)["mih"] is not None
    assert _data(client, h, cat=cats["Food"])["mih"] is None   # not per category
