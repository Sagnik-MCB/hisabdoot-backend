"""31 Dec 2026: with Show hidden on, a new plan failed "Money in hand must match your accounts".
The screen's money in hand counted the shown hidden entries (a GET), the save check did not
(a POST). Both now use calc.money_in_hand."""
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client):
    """Nov plan, a ₹1,000 visible and a ₹300 hidden expense in Nov; Dec has no plan yet."""
    t = register(client)
    unlock = onboard(client, t)
    h = auth(t)
    acc = client.get(f"{API}/accounts", headers=h).json()[0]["id"]
    make_plan(client, h, "2026-11", M=1000000)
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 100000, "date": "2026-11-10", "acc": acc})
    hid = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 30000, "date": "2026-11-11", "acc": acc, "hidden": True,
        "note": "", "enc_note": "ZW5j"}).json()
    return h, auth(t, unlock), hid["id"]


def _shown(client, h, mk="2026-12"):
    return client.get(f"{API}/plans/{mk}/money-in-hand", headers=h).json()["balance"]


def _save(client, h, M, mk="2026-12"):
    return client.post(f"{API}/plans", headers=h, json={"month_key": mk, "M": M, "items": []})


def test_show_hidden_on_plan_saves_with_shown_money(client):
    _, hu, _ = _setup(client)
    m = _shown(client, hu)
    assert m == 1000000 - 100000 - 30000   # the hidden expense counts while shown
    r = _save(client, hu, m)
    assert r.status_code == 201, r.text
    assert r.json()["M"] == m


def test_show_hidden_on_error_text_uses_shown_money(client):
    _, hu, _ = _setup(client)
    r = _save(client, hu, 1)
    assert r.status_code == 422
    assert r.json() == {"detail": "money_mismatch", "balance": 1000000 - 100000 - 30000}


def test_show_hidden_off_plan_saves(client):
    h, _, _ = _setup(client)
    m = _shown(client, h)
    assert m == 1000000 - 100000   # hidden entries count nowhere while hidden
    assert _save(client, h, m).status_code == 201


def test_show_hidden_off_error_text_uses_screen_money(client):
    h, _, _ = _setup(client)
    r = _save(client, h, 1)
    assert r.status_code == 422 and r.json()["balance"] == 1000000 - 100000


def test_picked_hidden_entries_only(client):
    """X-Reveal: only the hidden entries the user picked count, on screen and in the check."""
    h, hu, hid = _setup(client)
    other = {**hu, "X-Reveal": "t:someone-else"}
    picked = {**hu, "X-Reveal": f"t:{hid}"}
    assert _shown(client, other) == 900000
    assert _save(client, other, 870000).json()["balance"] == 900000
    assert _shown(client, picked) == 870000
    assert _save(client, picked, 870000).status_code == 201
