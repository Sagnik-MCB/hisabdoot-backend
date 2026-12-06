"""Sprint 6 (HIS-50..HIS-60): day-end reminder settings, day states and the Pending days list.

Decisions 06 Dec 2026: morning reminder 09:00 (editable); "No transactions today" on a day
that already has entries counts as Done for today; nothing is deleted."""
from app.services.calc import add_days, today_str
from tests.conftest import auth, make_plan, onboard, register

API = "/api/v1"


def _setup(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    accs = {a["name"]: a for a in client.get(f"{API}/accounts", headers=h).json()}
    return h, hu, accs


def test_defaults_follow_the_brd(client):
    h, _, _ = _setup(client)
    s = client.get(f"{API}/settings", headers=h).json()
    assert (s["rem_count"], s["rem_start"], s["rem_gap"], s["rem_morning"]) == (10, "21:00", 15, "09:00")
    assert s["rem_tone"] == "" and s["rem_tone_name"] == "Default alarm"


def test_reminder_settings_validation(client):
    h, _, _ = _setup(client)
    url = f"{API}/settings/reminders"
    r = client.patch(url, headers=h, json={"rem_count": 9})
    assert r.status_code == 422 and r.json()["detail"] == "min_reminders"
    for bad in [{"rem_count": 31}, {"rem_start": "9:00"}, {"rem_start": "24:00"}, {"rem_gap": 4},
                {"rem_gap": 61}, {"rem_morning": "9am"}, {"rem_tone": "x" * 501}, {"unknown": 1}]:
        assert client.patch(url, headers=h, json=bad).status_code == 422, bad
    tone = "content://media/internal/audio/media/42"
    r = client.patch(url, headers=h, json={"rem_count": 12, "rem_start": "20:30", "rem_gap": 10,
                                           "rem_morning": "08:15", "rem_tone": tone,
                                           "rem_tone_name": "Cesium"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert (s["rem_count"], s["rem_start"], s["rem_gap"], s["rem_morning"]) == (12, "20:30", 10, "08:15")
    assert s["rem_tone"] == tone and s["rem_tone_name"] == "Cesium"


def test_days_validation_and_none_with_entries_is_done(client):
    h, _, accs = _setup(client)
    make_plan(client, h)
    today = today_str()
    url = f"{API}/settings/days"
    assert client.patch(url, headers=h, json={add_days(today, 1): "done"}).json()["detail"] == "future_date"
    for bad in [{"2026-13-01": "done"}, {"yesterday": "done"}, {today: "skipped"}]:
        assert client.patch(url, headers=h, json=bad).status_code == 422, bad
    client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 500, "date": today, "acc": accs["Cash"]["id"]})
    days = client.patch(url, headers=h, json={today: "none"}).json()
    assert days[today] == "done"                                    # decision 3: nothing deleted
    assert len(client.get(f"{API}/transactions", headers=h).json()) >= 1


def test_pending_days_list(client):
    h, hu, accs = _setup(client)
    make_plan(client, h)
    today = today_str()
    d1 = today[:8] + "01"
    url = f"{API}/settings/days"
    client.patch(url, headers=h, json={d1: "pending", today: "pending"})
    cash = accs["Cash"]["id"]
    client.post(f"{API}/transactions", headers=h, json={"type": "expense", "amt": 100, "date": d1, "acc": cash})
    client.post(f"{API}/transactions", headers=hu, json={
        "type": "expense", "amt": 200, "date": d1, "acc": cash, "hidden": True})   # counts nowhere
    rows = client.get(f"{API}/settings/pending-days", headers=h).json()
    if d1 == today:
        assert rows == [{"date": today, "count": 1}]
    else:
        assert rows == [{"date": d1, "count": 1}, {"date": today, "count": 0}]
    # completing a day takes it off the list
    client.patch(url, headers=h, json={d1: "done", today: "none"})
    assert client.get(f"{API}/settings/pending-days", headers=h).json() == []
