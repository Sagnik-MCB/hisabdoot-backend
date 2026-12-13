"""Tests run against local Postgres `hisabdoot_test` (never SQLite, never a remote DB).

The schema is built with Alembic (0001 -> 0002 -> 0003 from versions_later), and every
test starts from empty tables."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEST_DB = os.environ.get("TEST_DATABASE_URL",
                         "postgresql+psycopg2://postgres@localhost:5432/hisabdoot_test")
assert "localhost" in TEST_DB or "127.0.0.1" in TEST_DB, "tests must use a local database"
os.environ["DATABASE_URL"] = TEST_DB
os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


def alembic_cfg(include_later: bool = True) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    locs = [str(ROOT / "alembic" / "versions")]
    if include_later:
        locs.append(str(ROOT / "alembic" / "versions_later"))
    cfg.set_main_option("version_locations", os.pathsep.join(locs))
    cfg.set_main_option("sqlalchemy.url", TEST_DB)
    cfg.attributes["configure_logger"] = False
    return cfg


def reset_schema() -> None:
    engine.dispose()
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


def build_schema(target: str = "head", include_later: bool = True) -> None:
    command.upgrade(alembic_cfg(include_later), target)
    engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _schema():
    reset_schema()
    build_schema("head")
    yield


def truncate_all() -> None:
    with engine.begin() as conn:
        tables = [r[0] for r in conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'"))]
        if tables:
            conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))


@pytest.fixture(autouse=True)
def _clean():
    truncate_all()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


PW = "correct-horse-1"


def register(client, email="a@hisab.dev", password=PW):
    # each test account registers from its own phone, so it gets its free month
    r = client.post("/api/v1/auth/register", json={"email": email, "password": password,
                                                   "device_id": "phone-" + email})
    assert r.status_code == 201, r.text
    return r.json()


def auth(tok: dict, unlock: str = None) -> dict:
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    if unlock:
        h["X-Unlock"] = unlock
    return h


def onboard(client, tok, password="app-pass-1", pattern=None) -> str:
    body = {"password": password}
    if pattern:
        body["pattern"] = pattern
    r = client.post("/api/v1/settings/onboard", json=body, headers=auth(tok))
    assert r.status_code == 200, r.text
    return r.json()["unlock_token"]


def make_plan(client, h, mk: str = None, items=(), M: int = None) -> dict:
    """Save a plan for `mk` (default: this month). Decisions 05 Dec 2026: entries need a plan,
    and M must equal the accounts' total at the month start, so when M is given the Cash
    opening balance is moved to make the total match."""
    from app.services.calc import today_str
    mk = mk or today_str()[:7]
    bal = client.get(f"/api/v1/plans/{mk}/money-in-hand", headers=h).json()["balance"]
    if M is not None and M != bal:
        cash = next(a for a in client.get("/api/v1/accounts", headers=h).json() if a["name"] == "Cash")
        r = client.patch(f"/api/v1/accounts/{cash['id']}", headers=h,
                         json={"opening": cash["opening"] + M - bal})
        assert r.status_code == 200, r.text
        bal = M
    r = client.post("/api/v1/plans", headers=h, json={"month_key": mk, "M": bal, "items": list(items)})
    assert r.status_code == 201, r.text
    return r.json()
