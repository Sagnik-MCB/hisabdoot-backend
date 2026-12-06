"""Sprint 8 (HIS-72..HIS-77): contacts and share history."""
import pytest

from app.services.phone import normalize_phone
from tests.conftest import auth, register

API = "/api/v1"


@pytest.mark.parametrize("raw,out", [
    ("9876543210", "+919876543210"), ("98765 43210", "+919876543210"), ("09876543210", "+919876543210"),
    ("919876543210", "+919876543210"), ("+91 98765-43210", "+919876543210"), ("(+91) 98765 43210", "+919876543210"),
    ("+44 20 7946 0958", "+442079460958"), ("0044 2079460958", "+442079460958"),
])
def test_number_rules(raw, out):
    assert normalize_phone(raw) == out


@pytest.mark.parametrize("raw", ["", "1", "12345", "5876543210", "98765432", "+91 5876543210", "+1234567",
                                 "abc9876543210", "+1234567890123456"])
def test_bad_numbers(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)


def _h(client, email="a@hisab.dev"):
    return auth(register(client, email=email))


def test_add_normalises_and_refuses_duplicates(client):
    h = _h(client)
    r = client.post(f"{API}/contacts", headers=h, json={"name": " Maa ", "phone": "098765 43210"})
    assert r.status_code == 201 and r.json()["phone"] == "+919876543210" and r.json()["name"] == "Maa"
    r = client.post(f"{API}/contacts", headers=h, json={"name": "Mum", "phone": "+91 98765 43210"})
    assert r.status_code == 409 and r.json()["detail"] == "duplicate_contact"
    r = client.post(f"{API}/contacts", headers=h, json={"name": "X", "phone": "12345"})
    assert r.status_code == 422 and r.json()["detail"] == "invalid_phone"
    assert client.post(f"{API}/contacts", headers=h, json={"name": "  ", "phone": "9876543211"}).status_code == 422
    other = client.post(f"{API}/contacts", headers=h, json={"name": "Baba", "phone": "9876543211"}).json()
    r = client.put(f"{API}/contacts/{other['id']}", headers=h, json={"phone": "9876543210"})
    assert r.status_code == 409
    r = client.put(f"{API}/contacts/{other['id']}", headers=h, json={"name": "Baba ji", "phone": "9876543212"})
    assert r.json()["name"] == "Baba ji" and r.json()["phone"] == "+919876543212"


def test_search_by_name_or_number(client):
    h = _h(client)
    client.post(f"{API}/contacts", headers=h, json={"name": "Riya Sen", "phone": "9876543210"})
    client.post(f"{API}/contacts", headers=h, json={"name": "Amit", "phone": "9123456780"})
    names = lambda s: [c["name"] for c in client.get(f"{API}/contacts", headers=h, params={"search": s}).json()]
    assert names("riya") == ["Riya Sen"]
    assert names("91234") == ["Amit"]
    assert names("98765 432") == ["Riya Sen"]
    assert names("") == ["Amit", "Riya Sen"]


def test_share_saves_new_contact_once_and_records_started(client):
    h = _h(client)
    body = {"name": "Riya", "phone": "98765 43210", "period": "Dec 2026", "pages": 6}
    c = client.post(f"{API}/contacts/share", headers=h, json=body).json()
    assert c["phone"] == "+919876543210" and len(c["history"]) == 1
    c2 = client.post(f"{API}/contacts/share", headers=h, json={**body, "name": "R", "phone": "+919876543210",
                                                             "period": "FY 2026–27", "pages": 2}).json()
    assert c2["id"] == c["id"] and c2["name"] == "Riya"                       # no duplicate, name kept
    assert len(client.get(f"{API}/contacts", headers=h).json()) == 1
    h0 = c2["history"][0]
    assert {"date", "period", "pages", "status"} <= set(h0) and h0["status"] == "started"
    c3 = client.post(f"{API}/contacts/share", headers=h, json={"contact_id": c["id"], "period": "Dec 2026"}).json()
    assert len(c3["history"]) == 3
    assert client.post(f"{API}/contacts/share", headers=h, json={"period": "x"}).status_code == 422
    assert client.post(f"{API}/contacts/share", headers=h, json={**body, "pages": 9}).status_code == 422


def test_delete_removes_history(client):
    h = _h(client)
    c = client.post(f"{API}/contacts/share", headers=h, json={"name": "Riya", "phone": "9876543210",
                                                            "period": "Dec 2026"}).json()
    assert client.delete(f"{API}/contacts/{c['id']}", headers=h).status_code == 204
    assert client.get(f"{API}/contacts", headers=h).json() == []
    c = client.post(f"{API}/contacts/share", headers=h, json={"name": "Riya", "phone": "9876543210",
                                                            "period": "Jan 2027"}).json()
    assert [x["period"] for x in c["history"]] == ["Jan 2027"]               # old history gone


def test_other_user_cannot_share_to_my_contact(client):
    ha = _h(client)
    c = client.post(f"{API}/contacts", headers=ha, json={"name": "Maa", "phone": "9876543210"}).json()
    hb = _h(client, "b@hisab.dev")
    assert client.post(f"{API}/contacts/share", headers=hb, json={"contact_id": c["id"], "period": "x"}).status_code == 404
    r = client.post(f"{API}/contacts/share", headers=hb, json={"name": "Maa", "phone": "9876543210", "period": "x"})
    assert r.json()["id"] != c["id"]                                         # B gets B's own contact
    assert len(client.get(f"{API}/contacts", headers=ha).json()[0]["history"]) == 0
