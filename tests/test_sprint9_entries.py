"""Sprint 9: HIS-79 bill photo, HIS-86 preview before saving, HIS-87 pending days on the plan."""
import base64

from app.services.calc import add_days, today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"
JPEG = base64.b64encode(b"\xff\xd8\xff" + b"x" * 1000).decode()


def _setup(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    acc = next(a for a in client.get(f"{API}/accounts", headers=h).json() if a["name"] == "Cash")["id"]
    return t, h, hu, acc


def _tx(client, h, acc, **kw):
    r = client.post(f"{API}/transactions", headers=h,
                    json={"type": "expense", "amt": 1000, "date": today_str(), "acc": acc, **kw})
    assert r.status_code == 201, r.text
    return r.json()


# ── HIS-79 ───────────────────────────────────────────────────────────────────

def test_photo_add_view_replace_remove(client):
    _, h, _, acc = _setup(client)
    make_plan(client, h)
    tx = _tx(client, h, acc, note="bill", tags=["Food", "Office"])
    assert tx["has_photo"] is False
    assert client.get(f"{API}/transactions/{tx['id']}/photo", headers=h).status_code == 404
    r = client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={"data": JPEG})
    assert r.status_code == 200 and r.json()["data"] == JPEG and r.json()["enc_data"] is None
    assert client.get(f"{API}/transactions/{tx['id']}", headers=h).json()["has_photo"] is True
    lst = client.get(f"{API}/transactions?limit=10", headers=h).json()
    assert lst[0]["has_photo"] is True and lst[0]["tags"] == ["Food", "Office"]
    other = JPEG[:-4] + "AAAA"
    client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={"data": other})
    assert client.get(f"{API}/transactions/{tx['id']}/photo", headers=h).json()["data"] == other
    assert client.delete(f"{API}/transactions/{tx['id']}/photo", headers=h).status_code == 204
    assert client.get(f"{API}/transactions/{tx['id']}", headers=h).json()["has_photo"] is False


def test_photo_limits_and_isolation(client):
    _, h, _, acc = _setup(client)
    make_plan(client, h)
    tx = _tx(client, h, acc)
    big = "A" * 420_001
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={"data": big}).status_code == 413
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=h,
                      json={"data": JPEG, "mime": "image/gif"}).status_code == 422
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={}).status_code == 422
    t2 = register(client, email="b@hisab.dev")
    h2 = auth(t2)
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=h2, json={"data": JPEG}).status_code == 404
    assert client.get(f"{API}/transactions/{tx['id']}/photo", headers=h2).status_code == 404


def test_hidden_entry_photo_is_encrypted_and_locked(client):
    _, h, hu, acc = _setup(client)
    make_plan(client, h)
    tx = _tx(client, h, acc)
    client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={"data": JPEG})
    # hiding with a plain photo is refused: the app encrypts it first (HD-11)
    r = client.patch(f"{API}/transactions/{tx['id']}", headers=hu, json={"hidden": True})
    assert r.status_code == 409 and r.json()["detail"] == "photo_not_encrypted"
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=h,
                      json={"enc_data": "Y2lwaGVy"}).status_code == 200
    assert client.patch(f"{API}/transactions/{tx['id']}", headers=hu, json={"hidden": True}).status_code == 200
    # locked: the photo of a hidden entry is not served
    assert client.get(f"{API}/transactions/{tx['id']}/photo", headers=h).status_code == 403
    p = client.get(f"{API}/transactions/{tx['id']}/photo", headers=hu).json()
    assert p["data"] is None and p["enc_data"] == "Y2lwaGVy"
    # a plain photo is never stored on a hidden entry
    assert client.put(f"{API}/transactions/{tx['id']}/photo", headers=hu,
                      json={"data": JPEG}).status_code == 422


def test_photo_survives_undo_and_travels_in_backup(client):
    _, h, hu, acc = _setup(client)
    make_plan(client, h)
    tx = _tx(client, h, acc)
    client.put(f"{API}/transactions/{tx['id']}/photo", headers=h, json={"data": JPEG})
    assert client.delete(f"{API}/transactions/{tx['id']}", headers=h).status_code == 204
    assert client.post(f"{API}/transactions/{tx['id']}/restore", headers=h).json()["has_photo"] is True
    dump = client.post(f"{API}/backup/export", headers=hu).json()
    assert [p["txn_id"] for p in dump["data"]["photos"]] == [tx["id"]]
    client.delete(f"{API}/transactions/{tx['id']}/photo", headers=h)
    bad = {**dump, "data": {**dump["data"], "photos": [{**dump["data"]["photos"][0], "txn_id": "nope"}]}}
    assert client.post(f"{API}/backup/import", headers=hu, json=bad).status_code == 422
    assert client.post(f"{API}/backup/import", headers=hu, json=dump).status_code == 200
    assert client.get(f"{API}/transactions/{tx['id']}/photo", headers=h).json()["data"] == JPEG


# ── HIS-86 ───────────────────────────────────────────────────────────────────

def test_preview_matches_the_real_save_and_saves_nothing(client):
    _, h, _, acc = _setup(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "Food", "E": 300_000, "type": "daily"}], M=1_000_000)
    food = p["items"][0]["id"]
    body = {"type": "expense", "amt": 45_000, "date": today_str(), "acc": acc, "item_id": food}
    r = client.post(f"{API}/transactions/preview", headers=h, json=body)
    assert r.status_code == 200, r.text
    pv = r.json()
    plan0 = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert pv["before"] == {"formula_es": plan0["formula_es"], "forecast_es": plan0["forecast_es"]}
    assert client.get(f"{API}/transactions", headers=h).json() == []            # nothing saved
    assert plan0["alerts"] == []
    _tx(client, h, acc, amt=45_000, item_id=food)
    plan1 = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert pv["after"] == {"formula_es": plan1["formula_es"], "forecast_es": plan1["forecast_es"]}
    it = plan1["items"][0]
    assert pv["items"][0]["after"]["remaining"] == it["remaining"] == 255_000
    assert pv["items"][0]["after"]["forecast"] == it["forecast"]
    assert pv["items"][0]["after"]["today_left"] == it["today_left"]


def test_preview_of_an_edit_and_of_income(client):
    _, h, _, acc = _setup(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "Gas", "E": 100_000, "type": "occasional"}], M=500_000)
    gas = p["items"][0]["id"]
    tx = _tx(client, h, acc, amt=90_000, item_id=gas)
    r = client.post(f"{API}/transactions/preview", headers=h, json={
        "type": "expense", "amt": 130_000, "date": today_str(), "acc": acc, "item_id": gas,
        "replace_id": tx["id"]}).json()
    assert r["after"]["formula_es"] - r["before"]["formula_es"] == -30_000   # over by 30,000
    assert r["items"][0]["before"]["spent"] == 90_000 and r["items"][0]["after"]["spent"] == 130_000
    assert client.get(f"{API}/transactions/{tx['id']}", headers=h).json()["amt"] == 90_000
    r = client.post(f"{API}/transactions/preview", headers=h, json={
        "type": "income", "amt": 5_000, "date": today_str(), "acc": acc}).json()
    assert r["after"]["formula_es"] - r["before"]["formula_es"] == 5_000 and r["items"] == []
    r = client.post(f"{API}/transactions/preview", headers=h, json={
        "type": "expense", "amt": 5_000, "date": "2025-01-10", "acc": acc})
    assert r.status_code == 422 and r.json()["detail"] == "no_plan_for_month"


# ── HIS-87 ───────────────────────────────────────────────────────────────────

def test_plan_counts_pending_days_and_clears(client):
    _, h, _, acc = _setup(client)
    mk = today_str()[:7]
    make_plan(client, h, mk)
    assert client.get(f"{API}/plans/{mk}", headers=h).json()["pending_days"] == 0
    td = today_str()
    days = {td: "pending"}
    prev_month_day = add_days(f"{mk}-01", -1)
    days[prev_month_day] = "pending"
    assert client.patch(f"{API}/settings/days", headers=h, json=days).status_code == 200
    pl = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert pl["pending_days"] == 1 and pl["pending_days_total"] == 2
    client.patch(f"{API}/settings/days", headers=h, json={td: "done", prev_month_day: "none"})
    pl = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert pl["pending_days"] == 0 and pl["pending_days_total"] == 0
