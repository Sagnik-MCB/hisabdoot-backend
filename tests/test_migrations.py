"""Live-upgrade simulation: old schema (0001 == pre-Sprint-1 create_all) with rows ->
upgrade to 0002 -> first register claims the rows -> 0003 NOT NULL applies.
Each test rebuilds the schema and restores `head` afterwards."""
import pytest
from alembic import command
from sqlalchemy import text

from app.core.security import legacy_hash_app_pin
from tests.conftest import alembic_cfg, auth, build_schema, engine, register, reset_schema

API = "/api/v1"


@pytest.fixture
def old_db(db):
    db.close()
    reset_schema()
    build_schema("0001")
    _insert_legacy()
    yield
    reset_schema()
    build_schema("head")


def _insert_legacy():
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO accounts (id, name, type, opening, sort_order, active) VALUES
              ('cash','Cash','cash',0,0,true), ('bank','Bank','savings',100000,1,true),
              ('cc','HDFC','credit',0,2,true), ('upi','UPI','UPI',0,3,true);
            INSERT INTO categories (id, name, icon, kind, sort_order) VALUES ('food','Food','x','expense',0);
            INSERT INTO monthly_plans (id, month_key, "M", saved_at) VALUES ('p1','2026-11',5000000,'2026-11-01');
            INSERT INTO plan_items (id, plan_id, name, "E", plan_e, type, done, hidden, removed, sort_order)
              VALUES ('i1','p1','Food',900000,900000,'daily',false,false,false,0);
            INSERT INTO transactions (id, type, amt, date, time, cat, acc, item_id, note, hidden, oneoff, pre_plan)
              VALUES ('t1','expense',5000,'2026-11-03','13:00','food','cash','i1','old',false,false,false);
            INSERT INTO contacts (id, name, phone) VALUES ('c1','Maa','9');
        """))
        conn.execute(text("INSERT INTO app_settings (id, pw_hash, pattern_hash, onboarded, app_lock) "
                          "VALUES ('main', :pw, :pat, true, true)"),
                     {"pw": legacy_hash_app_pin("oldpass1"), "pat": legacy_hash_app_pin("0124")})
    engine.dispose()


def _nulls():
    with engine.connect() as conn:
        return sum(conn.execute(text(f"SELECT count(*) FROM {t} WHERE user_id IS NULL")).scalar()
                   for t in ["accounts", "categories", "monthly_plans", "plan_items", "transactions",
                             "contacts", "app_settings"])


def test_stamp_upgrade_claim_then_not_null(old_db, client):
    # the live DB: tables exist, no alembic_version -> stamp 0001 then upgrade
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM alembic_version"))
    command.stamp(alembic_cfg(False), "0001")
    command.upgrade(alembic_cfg(False), "head")   # deployable head == 0002
    engine.dispose()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0002"
        types = dict(conn.execute(text("SELECT id, type FROM accounts")).all())
    assert types == {"cash": "cash", "bank": "bank", "cc": "card", "upi": "upi"}

    # 0003 refuses while unclaimed rows exist
    with pytest.raises(RuntimeError, match="rows without an owner"):
        command.upgrade(alembic_cfg(True), "0003")
    engine.dispose()

    a = register(client, "first@hisab.dev")
    ha = auth(a)
    accs = client.get(f"{API}/accounts", headers=ha).json()
    assert {x["id"] for x in accs} == {"cash", "bank", "cc", "upi"}   # no seed on top of legacy
    assert client.get(f"{API}/transactions/t1", headers=ha).json()["note"] == "old"
    assert client.get(f"{API}/plans/2026-11", headers=ha).json()["items"][0]["spent"] == 5000
    s = client.get(f"{API}/settings", headers=ha).json()
    assert s["onboarded"] and s["has_password"] and s["has_pattern"] and "pw_hash" not in s

    # legacy SHA-256 app password + pattern still unlock and are rehashed to Argon2id
    r = client.post(f"{API}/settings/unlock", headers=ha, json={"method": "password", "credential": "oldpass1"})
    assert r.status_code == 200 and r.json()["expires_in"] == 600
    r = client.post(f"{API}/settings/unlock", headers=ha, json={"method": "pattern", "credential": "1235"})
    assert r.status_code == 200
    with engine.connect() as conn:
        row = conn.execute(text("SELECT pw_hash, pattern_hash, user_id FROM app_settings WHERE id='main'")).one()
    assert row.pw_hash.startswith("$argon2id$") and row.pattern_hash.startswith("$argon2id$")
    assert row.user_id == a["user"]["id"]
    assert client.post(f"{API}/settings/unlock", headers=ha,
                       json={"method": "password", "credential": "oldpass1"}).status_code == 200
    assert _nulls() == 0

    b = register(client, "second@hisab.dev")
    hb = auth(b)
    assert len(client.get(f"{API}/accounts", headers=hb).json()) == 5
    assert client.get(f"{API}/transactions", headers=hb).json() == []
    assert client.get(f"{API}/transactions/t1", headers=hb).status_code == 404
    assert client.get(f"{API}/settings", headers=hb).json()["onboarded"] is False

    # later deploy: 0003 now succeeds
    command.upgrade(alembic_cfg(True), "head")
    engine.dispose()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0003"
        nullable = conn.execute(text(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name='transactions' AND column_name='user_id'")).scalar()
    assert nullable == "NO"


def test_baseline_is_idempotent_on_existing_tables(old_db):
    """An accidental `upgrade head` (without stamp) on the live DB must not fail or lose rows."""
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM alembic_version"))
    command.upgrade(alembic_cfg(False), "head")
    engine.dispose()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM transactions")).scalar() == 1


def test_first_user_on_empty_db_gets_defaults(client):
    a = register(client)
    assert len(client.get(f"{API}/accounts", headers=auth(a)).json()) == 5
