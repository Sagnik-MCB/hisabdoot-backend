from tests.conftest import make_plan, auth, onboard, register

API = "/api/v1"


def test_onboard_validation_and_flags(client):
    t = register(client)
    h = auth(t)
    assert client.post(f"{API}/settings/onboard", json={"password": "12345"}, headers=h).status_code == 422
    assert client.post(f"{API}/settings/onboard", json={"password": "123456", "pattern": "123"},
                       headers=h).status_code == 422
    assert client.post(f"{API}/settings/onboard", json={"password": "123456", "pattern": "1123"},
                       headers=h).status_code == 422
    r = client.post(f"{API}/settings/onboard", json={"password": "123456", "pattern": "1593"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["onboarded"] and body["has_password"] and body["has_pattern"] and body["unlock_token"]
    assert not any("hash" in k for k in body)
    assert client.post(f"{API}/settings/onboard", json={"password": "123456"}, headers=h).status_code == 409


def test_unlock_lockout(client):
    t = register(client)
    onboard(client, t, "app-pass-1")
    h = auth(t)
    for i in range(1, 3):
        r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "nope"})
        assert r.status_code == 401 and r.json()["fails"] == i
    r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "nope"})
    assert r.status_code == 401 and r.json()["locked_until"] > 0
    r = client.post(f"{API}/settings/unlock", headers=h, json={"method": "password", "credential": "app-pass-1"})
    assert r.status_code == 429 and r.json()["detail"] == "too_many_attempts"


def test_unlock_required_endpoints(client):
    t = register(client)
    unlock = onboard(client, t)
    h = auth(t)
    for method, path, body in [
        ("post", "/settings/change-password", {"current_password": "app-pass-1", "new_password": "newpass1"}),
        ("post", "/settings/set-pattern", {"pattern": "1234"}),
        ("post", "/settings/recovery-key/prepare", None),
        ("patch", "/settings/security", {"app_lock": True}),
        ("post", "/settings/bio", {"secret": "x" * 32}),
        ("post", "/backup/export", None),
        ("post", "/backup/import", {"data": {}}),
    ]:
        r = getattr(client, method)(API + path, headers=h, json=body)
        assert r.status_code == 403 and r.json()["detail"] == "unlock_required", path
    hu = auth(t, unlock)
    assert client.post(f"{API}/settings/set-pattern", headers=hu, json={"pattern": "12"}).status_code == 422
    assert client.post(f"{API}/settings/set-pattern", headers=hu, json={"pattern": "2468"}).status_code == 200
    assert client.post(f"{API}/settings/change-password", headers=hu,
                       json={"current_password": "app-pass-1", "new_password": "12345"}).status_code == 422
    assert client.post(f"{API}/settings/change-password", headers=hu,
                       json={"current_password": "wrong!", "new_password": "newpass1"}).status_code == 401
    r = client.post(f"{API}/settings/change-password", headers=hu,
                    json={"current_password": "app-pass-1", "new_password": "newpass1"})
    assert r.status_code == 200
    # the old unlock ends with the old password; the response carries a new one
    assert client.patch(f"{API}/settings/security", headers=hu, json={"app_lock": True}).status_code == 403
    hu = auth(t, r.json()["unlock_token"])
    assert client.post(f"{API}/settings/unlock", headers=h,
                       json={"method": "password", "credential": "newpass1"}).status_code == 200
    # security patch cannot write hashes any more
    assert client.patch(f"{API}/settings/security", headers=hu, json={"pw_hash": "x"}).status_code == 422
    assert client.patch(f"{API}/settings/security", headers=hu, json={"app_lock": True}).status_code == 200


def test_unlock_token_of_other_user_rejected(client):
    a = register(client, "a@hisab.dev")
    b = register(client, "b@hisab.dev")
    ua = onboard(client, a)
    r = client.post(f"{API}/settings/set-pattern", headers=auth(b, ua), json={"pattern": "1234"})
    assert r.status_code == 403


def test_recovery_key_flow_and_reset_rotates(client):
    t = register(client)
    unlock = onboard(client, t, "app-pass-1", "1234")
    h = auth(t)
    assert client.post(f"{API}/settings/recovery-key/initial", headers=h).status_code == 403
    key1 = client.post(f"{API}/settings/recovery-key/initial", headers=auth(t, unlock)).json()["key"]
    assert len(key1) == 19 and key1.count("-") == 3
    assert client.post(f"{API}/settings/recovery-key/initial", headers=auth(t, unlock)).status_code == 409

    bad = client.post(f"{API}/settings/reset-password", headers=h,
                      json={"recovery_key": "AAAA-BBBB-CCCC-DDDD", "new_password": "fresh-pw"})
    assert bad.status_code == 401
    # lowercase, spaces, no dashes still accepted
    sloppy = " " + key1.replace("-", " ").lower() + " "
    r = client.post(f"{API}/settings/reset-password", headers=h,
                    json={"recovery_key": sloppy, "new_password": "fresh-pw"})
    assert r.status_code == 200, r.text
    key2 = r.json()["new_recovery_key"]
    assert key2 != key1 and r.json()["unlock_token"]
    s = client.get(f"{API}/settings", headers=h).json()
    assert s["has_pattern"] is False and s["has_recovery"] is True
    # old key no longer works, new one does
    assert client.post(f"{API}/settings/reset-password", headers=h,
                       json={"recovery_key": key1, "new_password": "another1"}).status_code == 401
    assert client.post(f"{API}/settings/unlock", headers=h,
                       json={"method": "password", "credential": "fresh-pw"}).status_code == 200

    # prepare / commit rotation (old key valid until commit)
    hu = auth(t, client.post(f"{API}/settings/unlock", headers=h,
                             json={"method": "password", "credential": "fresh-pw"}).json()["unlock_token"])
    prep = client.post(f"{API}/settings/recovery-key/prepare", headers=hu).json()
    assert client.post(f"{API}/settings/recovery-key/commit", headers=hu,
                       json={"prepare_id": "nope"}).status_code == 409
    assert client.post(f"{API}/settings/recovery-key/commit", headers=hu,
                       json={"prepare_id": prep["prepare_id"]}).status_code == 204
    assert client.post(f"{API}/settings/reset-password", headers=h,
                       json={"recovery_key": prep["key"], "new_password": "third-pw"}).status_code == 200


def test_bio_and_keys(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    assert client.post(f"{API}/settings/unlock", headers=h,
                       json={"method": "bio", "credential": "s" * 32}).status_code == 401
    assert client.post(f"{API}/settings/bio", headers=hu, json={"secret": "s" * 32}).status_code == 200
    assert client.get(f"{API}/settings", headers=h).json()["bio_enabled"] is True
    assert client.post(f"{API}/settings/unlock", headers=h,
                       json={"method": "bio", "credential": "s" * 32}).status_code == 200

    assert client.get(f"{API}/settings/keys", headers=h).json() == {
        "kdf_iter": None, "salt_pw": None, "wrapped_dek_pw": None, "salt_rk": None, "wrapped_dek_rk": None}
    keys = {"kdf_iter": 600000, "salt_pw": "c2FsdA==", "wrapped_dek_pw": "d3JhcA==",
            "salt_rk": "c2FsdDI=", "wrapped_dek_rk": "d3JhcDI="}
    assert client.put(f"{API}/settings/keys", headers=h, json=keys).status_code == 200  # first time
    assert client.put(f"{API}/settings/keys", headers=h, json=keys).status_code == 403  # needs unlock
    assert client.put(f"{API}/settings/keys", headers=hu, json={"salt_pw": "not base64!"}).status_code == 422
    assert client.put(f"{API}/settings/keys", headers=hu, json=keys).status_code == 200
    assert client.get(f"{API}/settings/keys", headers=h).json() == keys
    assert client.get(f"{API}/settings", headers=h).json()["has_keys"] is True
    assert client.delete(f"{API}/settings/bio", headers=hu).status_code == 204


def test_hidden_needs_unlock(client):
    t = register(client)
    unlock = onboard(client, t)
    h, hu = auth(t), auth(t, unlock)
    acc = client.get(f"{API}/accounts", headers=h).json()[0]["id"]
    plan = make_plan(client, h, "2026-12", [
        {"name": "Visible", "E": 100000}, {"name": "", "E": 200000, "hidden": True, "enc_name": "Y2lwaGVy"}],
        M=1000000)
    assert len(plan["items"]) == 1  # hidden item omitted without unlock
    full = client.get(f"{API}/plans/2026-12?inc_hidden=true", headers=hu).json()
    hidden_item = next(i for i in full["items"] if i["hidden"])
    assert hidden_item["name"] == "Hidden item" and hidden_item["enc_name"] == "Y2lwaGVy"
    # HIS-43: a hidden item counts nowhere while hidden; decision 07 Dec 2026: while it is
    # shown, everything is worked out as if it was never hidden
    assert plan["approved_es"] == 900000 and full["approved_es"] == 700000

    t_hidden = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 500, "date": "2026-12-02", "acc": acc, "hidden": True,
        "note": "", "enc_note": "ZW5j"}).json()
    t_linked = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 700, "date": "2026-12-02", "acc": acc, "item_id": hidden_item["id"]}).json()
    t_vis = client.post(f"{API}/transactions", headers=h, json={
        "type": "expense", "amt": 900, "date": "2026-12-02", "acc": acc}).json()

    ids = {x["id"] for x in client.get(f"{API}/transactions", headers=h).json()}
    assert ids == {t_vis["id"]}  # hidden and HD-05 linked entries excluded
    assert client.get(f"{API}/transactions?inc_hidden=true", headers=h).status_code == 403
    assert len(client.get(f"{API}/transactions?inc_hidden=true", headers=hu).json()) == 3
    for tid in (t_hidden["id"], t_linked["id"]):
        assert client.get(f"{API}/transactions/{tid}", headers=h).status_code == 403
        assert client.put(f"{API}/transactions/{tid}", headers=h, json={"hidden": False}).status_code == 403
        assert client.delete(f"{API}/transactions/{tid}", headers=h).status_code == 403
    assert client.get(f"{API}/transactions/{t_hidden['id']}", headers=hu).json()["enc_note"] == "ZW5j"
    assert client.put(f"{API}/plans/2026-12/items/{hidden_item['id']}", headers=h,
                      json={"hidden": False}).status_code == 403
    assert client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": "2026-12-02",
                                                               "inc_hidden": True}).status_code == 403
    rep = client.post(f"{API}/reports/data", headers=h, json={"kind": "month", "date": "2026-12-02"}).json()
    assert rep["exp"] == 900 and rep["omitted"] is False   # HIS-46: nothing tells it was left out
