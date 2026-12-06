"""Sprint 7 (HIS-61..HIS-71): reports and the shareable HTML report."""
import re

from app.services.calc import today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client, pattern="1593"):
    t = register(client)
    unlock = onboard(client, t, pattern=pattern)
    h, hu = auth(t), auth(t, unlock)
    accs = {a["name"]: a["id"] for a in client.get(f"{API}/accounts", headers=h).json()}
    return t, h, hu, accs


def _pattern_headers(client, t, h, pattern="1593"):
    r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "pattern", "credential": pattern})
    assert r.status_code == 200, r.text
    return auth(t, r.json()["unlock_token"])


def _tx(client, h, acc, **kw):
    body = {"type": "expense", "amt": 10000, "date": today_str(), "acc": acc}
    body.update(kw)
    r = client.post(f"{API}/transactions", headers=h, json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _month(**kw):
    return {"kind": "month", "date": today_str(), **kw}


def test_week_runs_sunday_to_saturday(client):
    _, h, _, _ = _setup(client)
    for day, a, b in [("2026-12-06", "2026-12-06", "2026-12-12"),     # Sunday itself
                      ("2026-12-12", "2026-12-06", "2026-12-12"),     # Saturday
                      ("2027-01-01", "2026-12-27", "2027-01-02")]:    # across the year
        d = client.post(f"{API}/reports/data", headers=h, json={"kind": "week", "date": day}).json()
        assert (d["from_date"], d["to_date"]) == (a, b)
    fy = client.post(f"{API}/reports/data", headers=h, json={"kind": "fy", "date": "2027-02-10"}).json()
    assert (fy["from_date"], fy["to_date"], fy["label"]) == ("2026-04-01", "2027-03-31", "FY 2026–27")


def test_bad_period_is_refused(client):
    _, h, _, _ = _setup(client)
    assert client.post(f"{API}/reports/data", headers=h, json={"kind": "year"}).status_code == 422
    assert client.post(f"{API}/reports/data", headers=h, json={"kind": "day", "date": "2026-02-30"}).status_code == 422


def test_balance_and_savings_rate_leave_transfers_out(client):
    _, h, _, accs = _setup(client)
    make_plan(client, h)
    cash, bank = accs["Cash"], [v for k, v in accs.items() if k != "Cash"][0]
    _tx(client, h, cash, type="income", amt=100000)
    _tx(client, h, cash, amt=25000)
    _tx(client, h, cash, type="transfer", amt=40000, to_acc=bank)
    d = client.post(f"{API}/reports/data", headers=h, json=_month()).json()
    assert (d["inc"], d["exp"], d["bal"], d["rate"], d["omitted"]) == (100000, 25000, 75000, 75, False)


def test_locked_file_has_no_hidden_details_AT10(client):
    _, h, _, accs = _setup(client)
    make_plan(client, h)
    _tx(client, h, accs["Cash"], amt=31415, note="Lunch")
    _tx(client, h, accs["Cash"], amt=27182, hidden=True, note="", enc_note="U0VDUkVU")
    html = client.post(f"{API}/reports/html", headers=h, json=_month()).text
    assert "Lunch" in html and "₹314.15" in html
    assert "271.82" not in html and "U0VDUkVU" not in html
    d = client.post(f"{API}/reports/data", headers=h, json=_month()).json()
    assert d["exp"] == 31415 and d["omitted"] is False                 # totals still shown


def test_leave_amounts_and_notes_out_of_the_source_EX06(client):
    _, h, _, accs = _setup(client)
    make_plan(client, h)
    _tx(client, h, accs["Cash"], amt=31415, note="Lunch")
    html = client.post(f"{API}/reports/html?hide_amounts=true&hide_notes=true", headers=h, json=_month()).text
    assert "₹" not in html and "314" not in html and "Lunch" not in html


def test_file_is_self_contained_and_works_without_js_EX02_EX03(client):
    _, h, _, accs = _setup(client)
    make_plan(client, h)
    _tx(client, h, accs["Cash"], amt=5000)
    r = client.post(f"{API}/reports/html", headers=h, json=_month())
    html = r.text.lower()
    assert "<script" not in html and "http" not in html and " src=" not in html and "@import" not in html
    assert "url(" not in html and "<link" not in html and "<iframe" not in html
    for page in ["summary", "income", "expenses", "trends", "budgets", "transactions"]:
        assert page in html
    assert 'name="color-scheme"' in html and "prefers-color-scheme" in html          # EX-04 dark mode
    assert re.match(r'attachment; filename="HisabDoot_[A-Za-z0-9_]+\.html"', r.headers["content-disposition"])


def test_only_some_pages(client):
    _, h, _, _ = _setup(client)
    html = client.post(f"{API}/reports/html?pages=0,5", headers=h, json=_month()).text
    assert html.count('type="radio"') == 2


def test_including_hidden_needs_the_password_HD07(client):
    t, h, hu, accs = _setup(client)
    make_plan(client, h)
    _tx(client, h, accs["Cash"], amt=10000)
    _tx(client, h, accs["Cash"], amt=5000, hidden=True, note="", enc_note="eA==")
    body = _month(inc_hidden=True)
    r = client.post(f"{API}/reports/data", headers=h, json=body)
    assert r.status_code == 403 and r.json()["detail"] == "unlock_required"
    hp = _pattern_headers(client, t, h)
    r = client.post(f"{API}/reports/html", headers=hp, json=body)
    assert r.status_code == 403 and r.json()["detail"] == "password_required"
    assert client.post(f"{API}/reports/data", headers=hu, json=body).json()["exp"] == 15000
    assert client.post(f"{API}/reports/data", headers=hu, json=_month()).json()["exp"] == 10000


def test_decrypted_names_and_notes_only_with_inc_hidden(client):
    t, h, hu, accs = _setup(client)
    mk = today_str()[:7]
    make_plan(client, h, mk, [{"name": "", "E": 5000, "hidden": True, "enc_name": "TkFNRQ=="}], M=50000)
    tx = _tx(client, h, accs["Cash"], amt=2000, hidden=True, note="", enc_note="Tk9URQ==")
    refs = client.get(f"{API}/reports/hidden-refs?from_date={mk}-01&to_date={today_str()}", headers=hu).json()
    assert [r["enc"] for r in refs["items"]] == ["TkFNRQ=="]
    assert [(r["id"], r["enc"]) for r in refs["notes"]] == [(tx["id"], "Tk9URQ==")]
    hp = _pattern_headers(client, t, h)
    assert client.get(f"{API}/reports/hidden-refs?from_date={mk}-01&to_date={today_str()}",
                      headers=hp).status_code == 403
    item_id = refs["items"][0]["id"]
    revealed = {"names": {item_id: "Surprise gift"}, "notes": {tx["id"]: "For Riya"}}
    html = client.post(f"{API}/reports/html", headers=hu, json=_month(inc_hidden=True, **revealed)).text
    assert "Surprise gift" in html and "For Riya" in html
    r = client.post(f"{API}/reports/html", headers=h, json=_month(**revealed))
    assert r.status_code == 422                                              # never without inc_hidden
    d = client.post(f"{API}/reports/data", headers=hu, json=_month(inc_hidden=True)).json()
    assert any(row["k"] == "Hidden item" for row in d["budget"])             # no names sent: placeholder
