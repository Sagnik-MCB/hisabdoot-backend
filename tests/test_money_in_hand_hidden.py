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
    assert client.get(f"{API}/plans/2026-12", headers=hu).json()["M"] == m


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


def _plan(client, h, mk="2026-12"):
    return client.get(f"{API}/plans/{mk}", headers=h).json()


def test_plan_saved_with_hidden_on_matches_accounts_both_ways(client):
    """1 Jan 2027: M is saved without hidden entries; while shown they are added back."""
    h, hu, _ = _setup(client)
    assert _save(client, hu, 870000).status_code == 201
    off, on = _plan(client, h), _plan(client, hu)
    assert off["M"] == off["M0"] == 900000 == _shown(client, h)
    assert on["M"] == on["M0"] == 870000 == _shown(client, hu)
    assert off["start_es"] == 900000 and on["start_es"] == 870000
    assert on["approved_es"] - off["approved_es"] == -30000
    assert on["formula_es"] - off["formula_es"] == -30000


def test_plan_saved_with_hidden_off_matches_when_shown(client):
    h, hu, hid = _setup(client)
    assert _save(client, h, 900000).status_code == 201
    assert _plan(client, hu)["M"] == 870000
    assert _plan(client, {**hu, "X-Reveal": "t:someone-else"})["M"] == 900000
    assert _plan(client, {**hu, "X-Reveal": f"t:{hid}"})["M"] == 870000


def test_money_edit_with_hidden_on_is_the_same_change(client):
    """Typing a new money in hand while hidden is shown makes the same saving change."""
    h, hu, _ = _setup(client)
    _save(client, h, 900000)
    r = client.patch(f"{API}/plans/2026-12", headers=hu, json={"M": 875000})
    assert r.status_code == 200, r.text
    off, on = _plan(client, h), _plan(client, hu)
    assert off["M"] == 905000 and on["M"] == 875000
    assert off["M0"] == 900000 and on["M0"] == 870000
    for hh in (h, hu):
        pend = client.get(f"{API}/plans/2026-12/pending", headers=hh).json()
        assert [p["amt"] for p in pend if p["key"] == "m:plan"] == [5000]
