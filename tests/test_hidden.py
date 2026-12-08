"""Sprint 5 (HIS-43..HIS-49): hidden means "as if it never existed" (decisions 06 Dec 2026),
and unhiding or changing lock settings needs the password or biometric, not the pattern."""
from app.services.calc import add_month, today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client, pattern="1593"):
    t = register(client)
    unlock = onboard(client, t, pattern=pattern)
    h, hu = auth(t), auth(t, unlock)
    accs = {a["name"]: a for a in client.get(f"{API}/accounts", headers=h).json()}
    return t, h, hu, accs


def _pattern_headers(client, t, h, pattern="1593"):
    r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "pattern", "credential": pattern})
    assert r.status_code == 200, r.text
    return auth(t, r.json()["unlock_token"])


def _bal(client, h, acc_id):
    return next(a for a in client.get(f"{API}/accounts", headers=h).json() if a["id"] == acc_id)["balance"]


def _plan(client, h, mk):
    return client.get(f"{API}/plans/{mk}", headers=h).json()


def test_hiding_an_item_is_as_if_never_set(client):
    _, h, hu, accs = _setup(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "Food", "E": 9000}, {"name": "Gift", "E": 5000}], M=100000)
    assert p["approved_es"] == 86000
    gift = next(i for i in p["items"] if i["name"] == "Gift")
    cash = accs["Cash"]["id"]
    before = _bal(client, h, cash)
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 7000, "date": today_str(), "acc": cash, "item_id": gift["id"]})
    # over its estimate, but hidden later: no pending change, no alert, no record
    r = client.patch(f"{API}/plans/{mk}/items/{gift['id']}", headers=hu,
                     json={"hidden": True, "name": "", "enc_name": "Z2lmdA=="})
    assert r.status_code == 200
    pl = _plan(client, h, mk)
    assert pl["approved_es"] == pl["formula_es"] == 91000      # estimate as if never set
    assert pl["pending_count"] == 0 and pl["pending_delta"] == 0
    assert [i["name"] for i in pl["items"]] == ["Food"]
    # decisions 07/08 Dec 2026: while shown, figures count it, but it asks for no approval
    assert client.get(f"{API}/plans/{mk}/pending?inc_hidden=true", headers=hu).json() == []
    assert _bal(client, h, cash) == before                       # its entry left the balance too
    assert client.get(f"{API}/plans/{mk}/money-in-hand", headers=h).status_code == 200
    unlocked = client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hu).json()
    assert len(unlocked["items"]) == 2 and unlocked["pending_count"] == 0
    # shown: its estimate and the ₹20 over it count, as if never hidden and already approved
    assert unlocked["approved_es"] == unlocked["formula_es"] == 84000
    assert _bal(client, hu, cash) == before - 7000                 # its entry is in the balance
    assert pl["alerts"] == [] and pl["exceeded"] == []          # nothing about it while locked


def test_unhide_brings_it_back_and_needs_password(client):
    t, h, hu, _ = _setup(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "", "E": 5000, "hidden": True, "enc_name": "eA=="}], M=50000)
    assert p["approved_es"] == 50000
    item = client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hu).json()["items"][0]
    hp = _pattern_headers(client, t, h)
    assert client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hp).status_code == 200  # pattern reveals
    r = client.patch(f"{API}/plans/{mk}/items/{item['id']}", headers=hp, json={"hidden": False, "name": "Gift"})
    assert r.status_code == 403 and r.json()["detail"] == "password_required"
    r = client.patch(f"{API}/plans/{mk}/items/{item['id']}", headers=hu,
                     json={"hidden": False, "name": "Gift", "enc_name": None})
    assert r.status_code == 200 and r.json()["name"] == "Gift"
    assert _plan(client, h, mk)["approved_es"] == 45000


def test_hidden_entry_counts_nowhere(client):
    t, h, hu, accs = _setup(client)
    mk = today_str()[:7]
    p = make_plan(client, h, mk, [{"name": "Food", "E": 9000}], M=100000)
    food = p["items"][0]
    cash = accs["Cash"]["id"]
    before = _bal(client, h, cash)
    tx = {"type": "expense", "date": today_str(), "acc": cash}
    hid = client.post(f"{API}/transactions", headers=hu, json={
        **tx, "amt": 9500, "item_id": food["id"], "hidden": True, "note": "", "enc_note": "eA=="}).json()
    client.post(f"{API}/transactions", headers=hu, json={**tx, "amt": 400, "hidden": True})
    client.post(f"{API}/transactions", headers=hu, json={
        "type": "income", "amt": 3000, "date": today_str(), "acc": cash, "hidden": True})
    pl = _plan(client, h, mk)
    assert pl["items"][0]["spent"] == 0 and pl["items"][0]["status"] == "Safe"
    assert pl["pending_count"] == 0 and pl["alerts"] == [] and pl["exceeded"] == []
    assert pl["approved_es"] == pl["formula_es"] == 91000
    assert _bal(client, h, cash) == before
    rep = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": today_str()}).json()
    assert rep["exp"] == 0 and rep["inc"] == 0 and rep["omitted"] is False
    # unhiding the entry needs the password; then it counts again
    hp = _pattern_headers(client, t, h)
    r = client.put(f"{API}/transactions/{hid['id']}", headers=hp, json={"hidden": False, "note": "x"})
    assert r.status_code == 403 and r.json()["detail"] == "password_required"
    assert client.put(f"{API}/transactions/{hid['id']}", headers=hu,
                      json={"hidden": False, "note": "x", "enc_note": None}).status_code == 200
    pl = _plan(client, h, mk)
    assert pl["items"][0]["spent"] == 9500 and pl["items"][0]["status"] == "Exceeded"
    assert pl["pending_delta"] == -500 and len(pl["exceeded"]) == 1


def test_approved_change_stops_counting_when_hidden(client):
    _, h, hu, accs = _setup(client)
    mk = today_str()[:7]
    make_plan(client, h, mk, [{"name": "Food", "E": 9000}], M=100000)
    t = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 600, "date": today_str(), "acc": accs["Cash"]["id"]}).json()
    keys = [x["key"] for x in client.get(f"{API}/plans/{mk}/pending", headers=h).json()]
    client.post(f"{API}/plans/{mk}/approve", headers=h, json={"keys": keys})
    assert _plan(client, h, mk)["approved_es"] == 90400
    client.put(f"{API}/transactions/{t['id']}", headers=h, json={"hidden": True})
    pl = _plan(client, h, mk)
    assert pl["approved_es"] == 91000 and pl["pending_count"] == 0 and pl["changes"] == []
    assert len(client.get(f"{API}/plans/{mk}?inc_hidden=true", headers=hu).json()["changes"]) == 1


def test_hiding_in_a_closed_month_updates_its_record(client):
    _, h, hu, accs = _setup(client)
    prev = add_month(today_str()[:7], -1)
    p = make_plan(client, h, prev, [{"name": "Food", "E": 3000}, {"name": "Gift", "E": 2000}])
    for it in p["items"]:
        client.post(f"{API}/plans/{prev}/items/{it['id']}/toggle-done", headers=h)
    keys = [x["key"] for x in client.get(f"{API}/plans/{prev}/pending", headers=h).json()]
    client.post(f"{API}/plans/{prev}/approve", headers=h, json={"keys": keys})
    c = client.post(f"{API}/plans/{prev}/close", headers=h).json()
    assert c["closed_estimates"] == 5000
    gift = next(i for i in p["items"] if i["name"] == "Gift")
    client.patch(f"{API}/plans/{prev}/items/{gift['id']}", headers=hu,
                 json={"hidden": True, "name": "", "enc_name": "eA=="})
    after = _plan(client, h, prev)
    assert after["closed_estimates"] == 3000
    assert after["closed_end_es"] == after["approved_es"] == c["closed_end_es"]   # unused item: ES same


def test_lock_settings_need_password_or_bio(client):
    t, h, hu, _ = _setup(client)
    hp = _pattern_headers(client, t, h)
    for method, path, body in [
        ("patch", "/settings/security", {"app_lock": True}),
        ("post", "/settings/set-pattern", {"pattern": "7531"}),
        ("post", "/settings/recovery-key/prepare", None),
        ("post", "/settings/bio", {"secret": "s" * 32}),
        ("delete", "/settings/bio", None),
    ]:
        kw = {"json": body} if body is not None else {}
        r = getattr(client, method)(f"{API}{path}", headers=hp, **kw)
        assert r.status_code == 403 and r.json()["detail"] == "password_required", path
    assert client.patch(f"{API}/settings/security", headers=hu, json={"app_lock": True}).status_code == 200
    # wrong attempts: pattern and password share one counter (HIS-48)
    for _ in range(2):
        client.post(f"{API}/settings/unlock", headers=h, json={"method": "pattern", "credential": "1111"})
    r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "nope"})
    assert r.status_code == 401 and r.json()["locked_until"] > 0
