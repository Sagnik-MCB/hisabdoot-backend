"""13 Dec 2026: after the password the user picks which hidden items and entries to show
(X-Reveal). Only those appear and count; the rest stay as if they never existed."""
from app.services.calc import today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    mk = today_str()[:7]
    items = [{"name": f"I{n}", "E": 1000 * n} for n in range(1, 6)]
    p = make_plan(client, h, mk, items, M=100000)
    ids = {i["name"]: i["id"] for i in p["items"]}
    cash = next(a for a in client.get(f"{API}/accounts", headers=h).json() if a["name"] == "Cash")["id"]
    for name, iid in ids.items():
        r = client.post(f"{API}/transactions", headers=h, json={
            "type": "expense", "amt": 100, "date": today_str(), "acc": cash, "item_id": iid})
        assert r.status_code == 201
        r = client.patch(f"{API}/plans/{mk}/items/{iid}", headers=hu,
                         json={"hidden": True, "name": "", "enc_name": "eA=="})
        assert r.status_code == 200, r.text
    loose = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 700, "date": today_str(), "acc": cash}).json()
    r = client.patch(f"{API}/transactions/{loose['id']}", headers=hu, json={"hidden": True, "note": None, "enc_note": "eA=="})
    assert r.status_code == 200, r.text
    return h, hu, mk, ids, loose["id"], cash


def _sel(hu, *keys):
    return {**hu, "X-Reveal": ",".join(keys)}


def test_pick_first_and_third(client):
    h, hu, mk, ids, loose, cash = _setup(client)
    full = client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hu).json()
    assert len(full["items"]) == 5
    hs = _sel(hu, f"i:{ids['I1']}", f"i:{ids['I3']}")
    pl = client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hs).json()
    assert sorted(i["name"] for i in pl["items"]) == ["I1", "I3"] or len(pl["items"]) == 2
    assert {i["id"] for i in pl["items"]} == {ids["I1"], ids["I3"]}
    # saving counts the two picked estimates only: 100000 - 1000 - 3000
    assert pl["approved_es"] == 96000
    tx = client.get(f"{API}/transactions?inc_hidden=true", headers=hs).json()
    assert {t["item_id"] for t in tx} == {ids["I1"], ids["I3"]}
    # nothing picked: the same as locked
    locked = client.get(f"{API}/plans/{mk}", headers=h).json()
    assert locked["items"] == [] and locked["approved_es"] == 100000
    # balance: 2 picked entries out of 6 hidden ones
    bal = lambda hh: next(a for a in client.get(f"{API}/accounts", headers=hh).json() if a["id"] == cash)["balance"]  # noqa: E731
    assert bal(h) - bal(hs) == 200
    assert bal(h) - bal(hu) == 500 + 700


def test_pick_a_loose_entry(client):
    h, hu, mk, ids, loose, cash = _setup(client)
    hs = _sel(hu, f"t:{loose}")
    tx = client.get(f"{API}/transactions?inc_hidden=true", headers=hs).json()
    assert [t["id"] for t in tx] == [loose]
    assert client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hs).json()["items"] == []


def test_all_header_shows_everything(client):
    h, hu, mk, ids, loose, cash = _setup(client)
    hs = _sel(hu, "all")
    assert len(client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hs).json()["items"]) == 5
    assert len(client.get(f"{API}/transactions?inc_hidden=true", headers=hs).json()) == 6


def test_hidden_index(client):
    h, hu, mk, ids, loose, cash = _setup(client)
    assert client.get(f"{API}/settings/hidden-index", headers=h).status_code == 403
    r = client.get(f"{API}/settings/hidden-index", headers=hu).json()
    assert {i["id"] for i in r["items"]} == set(ids.values())
    assert all(i["entries"] == 1 and i["enc_name"] for i in r["items"])
    assert [e["id"] for e in r["entries"]] == [loose]


def test_report_respects_pick(client):
    h, hu, mk, ids, loose, cash = _setup(client)
    body = {"kind": "month", "date": today_str(), "inc_hidden": True}
    plain = client.post(f"{API}/reports/data", headers=h, json={**body, "inc_hidden": False}).json()
    r = client.post(f"{API}/reports/data", headers=_sel(hu, f"i:{ids['I2']}"), json=body)
    assert r.status_code == 200, r.text
    assert r.json()["exp"] - plain["exp"] == 100        # only the picked item's entry
    full = client.post(f"{API}/reports/data", headers=hu, json=body).json()
    assert full["exp"] - plain["exp"] == 500 + 700
