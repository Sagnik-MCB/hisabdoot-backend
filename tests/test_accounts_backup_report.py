from app.services.report import _fmt, _short
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def test_account_type_validation_and_archive(client):
    t = register(client)
    h = auth(t)
    for bad in ["savings", "credit", "UPI", "foo"]:
        r = client.post(f"{API}/accounts", headers=h, json={"name": "x", "type": bad})
        assert r.status_code == 422, bad
    assert client.post(f"{API}/accounts", headers=h, json={"name": "x", "type": "bank",
                                                           "opening": -1}).status_code == 422
    acc = client.post(f"{API}/accounts", headers=h, json={"name": "SBI", "type": "bank", "opening": 1000}).json()
    assert acc["active"] is True and len(acc["id"]) == 32
    make_plan(client, h, "2026-12")
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 100, "date": "2026-12-02", "acc": acc["id"]})
    assert client.get(f"{API}/accounts", headers=h).json()[-1]["balance"] == 900
    r = client.delete(f"{API}/accounts/{acc['id']}", headers=h)
    assert r.status_code == 409 and r.json()["detail"] == "account_in_use"
    r = client.patch(f"{API}/accounts/{acc['id']}", headers=h, json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    assert client.put(f"{API}/accounts/{acc['id']}", headers=h, json={"type": "credit"}).status_code == 422
    empty = client.post(f"{API}/accounts", headers=h, json={"name": "W", "type": "wallet"}).json()
    assert client.delete(f"{API}/accounts/{empty['id']}", headers=h).status_code == 204


def _seed_some(client, h):
    acc = client.get(f"{API}/accounts", headers=h).json()[0]["id"]
    make_plan(client, h, "2026-12", [{"name": "Food", "E": 50000}], M=100000)
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 1234, "date": "2026-12-02", "acc": acc, "note": "keep me"})
    client.post(f"{API}/contacts", headers=h, json={"name": "Maa", "phone": "9876543210"})


def test_backup_roundtrip_and_invalid_import_keeps_data(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    _seed_some(client, h)
    exp = client.post(f"{API}/backup/export", headers=hu)
    assert exp.status_code == 200
    dump = exp.json()
    assert dump["version"] == 2 and len(dump["data"]["transactions"]) == 1
    text = exp.text
    assert "pw_hash" not in text and "recovery_hash" not in text and "user_id" not in text

    before = client.get(f"{API}/transactions", headers=h).json()
    # invalid payloads -> 422, nothing changes
    bad_ref = {"version": 2, "data": {**dump["data"], "transactions": [
        {**dump["data"]["transactions"][0], "acc": "someone-elses-account"}]}}
    bad_type = {"version": 2, "data": {**dump["data"], "transactions": [
        {**dump["data"]["transactions"][0], "amt": "12.5"}]}}
    for payload in [{}, {"version": 2, "data": {}}, {"data": {"accounts": "nope"}}, bad_ref, bad_type]:
        r = client.post(f"{API}/backup/import", headers=hu, json=payload)
        assert r.status_code == 422, payload
    assert client.get(f"{API}/transactions", headers=h).json() == before

    # valid restore replaces data
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 1, "date": "2026-12-03",
        "acc": client.get(f"{API}/accounts", headers=h).json()[0]["id"]})
    r = client.post(f"{API}/backup/import", headers=hu, json=dump)
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/transactions", headers=h).json()
    assert [x["note"] for x in after] == ["keep me"]
    assert client.get(f"{API}/plans/2026-12", headers=h).status_code == 200
    # app password survives a restore (security fields are never imported)
    assert client.post(f"{API}/settings/unlock", headers=h,
                       json={"method": "password", "credential": "app-pass-1"}).status_code == 200


def test_backup_cannot_take_other_users_ids(client):
    a = register(client, "a@hisab.dev")
    ua = onboard(client, a)
    _seed_some(client, auth(a))
    dump = client.post(f"{API}/backup/export", headers=auth(a, ua)).json()
    b = register(client, "b@hisab.dev")
    ub = onboard(client, b)
    r = client.post(f"{API}/backup/import", headers=auth(b, ub), json=dump)
    assert r.status_code == 409 and r.json()["detail"] == "backup_id_conflict"
    assert len(client.get(f"{API}/transactions", headers=auth(a)).json()) == 1
    assert len(client.get(f"{API}/accounts", headers=auth(b)).json()) == 5


def test_indian_format():
    assert _fmt(0) == "₹0"
    assert _fmt(100000) == "₹1,000"
    assert _fmt(10000000) == "₹1,00,000"
    assert _fmt(1234567850) == "₹1,23,45,678.50"
    assert _fmt(-5050) == "−₹50.50"
    assert _short(95000) == "₹950"
    assert _short(150000) == "₹1.5k"
    assert _short(1200000) == "₹12k"
    assert _short(25000000) == "₹2.5L"
    assert _short(1200000000) == "₹1.2Cr"


def test_report_html_uses_full_amounts(client):
    t = register(client)
    h = auth(t)
    acc = client.get(f"{API}/accounts", headers=h).json()[0]["id"]
    make_plan(client, h, "2026-12")
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 12345678, "date": "2026-12-02", "acc": acc})
    r = client.post(f"{API}/reports/html", headers=h, json={"kind": "month", "date": "2026-12-02"})
    assert r.status_code == 200 and "₹1,23,456.78" in r.text
    d = client.post(f"{API}/reports/data", headers=h, json={"kind": "week", "date": "2026-12-06"}).json()
    assert d["from_date"] == "2026-12-06" and d["to_date"] == "2026-12-12"  # HIS-62: Sunday-Saturday


def test_plan_out_fields(client):
    from app.services.calc import today_str
    t = register(client)
    h = auth(t)
    mk = today_str()[:7]
    acc = client.get(f"{API}/accounts", headers=h).json()[0]["id"]
    plan = make_plan(client, h, mk, [{"name": "Food", "E": 3000}], M=1000000)
    assert plan["start_es"] == 997000 and plan["pending_delta"] == 0
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 5000, "date": today_str(), "acc": acc, "item_id": plan["items"][0]["id"]})
    p = client.get(f"{API}/plans/{mk}", headers=h).json()
    it = p["items"][0]
    assert it["can"] == 0 and it["today_left"] < 0 and it["today_left"] == it["limit"] - 5000
    assert it["status"] == "Exceeded"
    assert len(p["id"]) == 32


def test_at12_restore_returns_data_and_settings(client):
    """AT-12 (HIS-42): a backup restored after reinstalling brings back data and settings."""
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    _seed_some(client, h)
    client.patch(f"{API}/settings/last-choice", headers=h, json={"acc": "x1", "item:cat": "unplanned"})
    dump = client.post(f"{API}/backup/export", headers=hu).json()
    snapshot = {k: client.get(f"{API}/{k}", headers=h).json() for k in ("accounts", "categories", "transactions", "contacts")}
    settings = client.get(f"{API}/settings", headers=h).json()
    # the phone is lost: things change on the server meanwhile, then the backup is restored
    client.patch(f"{API}/settings/last-choice", headers=h, json={"acc": "other"})
    client.post(f"{API}/contacts", headers=h, json={"name": "New", "phone": "9876543211"})
    assert client.post(f"{API}/backup/import", headers=hu, json=dump).status_code == 200
    for k, v in snapshot.items():
        assert client.get(f"{API}/{k}", headers=h).json() == v, k
    assert client.get(f"{API}/settings", headers=h).json()["last_choice"] == settings["last_choice"]
