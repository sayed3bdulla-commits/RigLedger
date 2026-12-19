"""Test configuration.

Integration tests use a real PostgreSQL given by TEST_DATABASE_URL (default: the
disposable container from docker-compose.dev.yml on 127.0.0.1:5433). They are skipped
with an explicit reason if that database is not reachable — never silently passed.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

os.environ.setdefault("APP_ENV", "test")
# The test database is seeded as one fixed install, whatever the machine: Bahrain's timezone and
# Bahraini dinars with their 0.376 peg (a new install is UTC and dollars only; see migrations
# 0002 and 0045). Tests about the neutral defaults run the migrations with these unset.
os.environ.setdefault("DEFAULT_TIMEZONE", "Asia/Bahrain")
os.environ.setdefault("LOCAL_CURRENCY", "BHD")

DEFAULT_TEST_DB = "postgresql+psycopg://gpu:gpu@127.0.0.1:5433/gpu_test"


@pytest.fixture(autouse=True)
def _no_live_kryptex_check(monkeypatch):
    """Adding a Kryptex account asks the pool once whether the coin exists; tests never reach it
    (a test that needs an answer replaces `kryptex.pool_exists`)."""
    from app.integrations import kryptex

    monkeypatch.setattr(kryptex, "pool_exists", lambda _http, _coin: True)


@pytest.fixture(autouse=True)
def _first_due_month(monkeypatch):
    """The dues tests were written for a panel whose first due month is 2026-11 (its earlier days
    roll into it): pinned here, unless a test unpins it (`dues.DEFAULT_FIRST_MONTH = None`) to
    see the books' own first month."""
    from app.services import dues

    monkeypatch.setattr(dues, "DEFAULT_FIRST_MONTH", "2026-11")


@pytest.fixture
def with_fee(monkeypatch):
    """A default fee of $1.25 a month when no rules are stored (a new install has none)."""
    from decimal import Decimal

    from app.services import dues

    monkeypatch.setattr(dues, "MONTHLY_FEE", Decimal("1.25"))


@pytest.fixture(scope="session")
def db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB)
    engine = create_engine(url, connect_args={"connect_timeout": 3})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except OperationalError as exc:
        pytest.skip(f"test database not reachable at {url}: {exc.orig}")
    finally:
        engine.dispose()
    return url


BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config(url: str):
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


def reset_schema(url: str) -> None:
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()


@pytest.fixture(scope="session")
def migrated_engine(db_url):
    """Fresh schema built by running every migration (not by create_all)."""
    from alembic import command

    reset_schema(db_url)
    command.upgrade(alembic_config(db_url), "head")
    engine = create_engine(db_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(migrated_engine):
    """ORM session inside a transaction that is rolled back after the test.

    Statements expected to fail should run inside `db.begin_nested()` so only that
    savepoint is rolled back."""
    conn = migrated_engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


TEST_SECRET = "test-secret-key-" + "x" * 32


class ApiHarness:
    """TestClient whose requests all run inside one outer transaction (rolled back after
    the test). App-level commits become savepoint releases, so tests are isolated even
    though the audit log is append-only."""

    def __init__(self, conn, settings, client):  # noqa: ANN001
        self.conn = conn
        self.settings = settings
        self.client = client

    def session(self) -> Session:
        return Session(bind=self.conn, join_transaction_mode="create_savepoint")


def build_harness(conn, **settings_overrides) -> ApiHarness:  # noqa: ANN001
    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.db.session import get_db
    from app.main import create_app

    def override_db():
        s = Session(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield s
        finally:
            s.close()

    # Off for tests about something else; TestActionPassword switches it on.
    params = {
        "app_env": "test",
        "secret_key": TEST_SECRET,
        "require_action_password": False,
        **settings_overrides,
    }
    settings = Settings(_env_file=None, **params)
    app = create_app(settings)
    app.dependency_overrides[get_db] = override_db
    base_url = "https://testserver" if settings.is_production else "http://testserver"
    # 203.0.113.0/24 is a documentation range (RFC 5737).
    client = TestClient(app, base_url=base_url, client=("203.0.113.10", 50000))
    return ApiHarness(conn, settings, client)


@pytest.fixture
def api_conn(migrated_engine):
    conn = migrated_engine.connect()
    outer = conn.begin()
    try:
        yield conn
    finally:
        outer.rollback()
        conn.close()


@pytest.fixture
def api(api_conn) -> ApiHarness:
    return build_harness(api_conn)


@pytest.fixture
def use_database(monkeypatch):
    """Point app.db.session at a given database URL for the duration of a test."""
    from app.core.config import Settings
    from app.db import session as db_session

    def _use(url: str) -> Settings:
        settings = Settings(_env_file=None, app_env="test", database_url=url)
        monkeypatch.setattr(db_session, "get_settings", lambda: settings)
        db_session.get_engine.cache_clear()
        db_session.get_sessionmaker.cache_clear()
        return settings

    yield _use
    db_session.get_engine.cache_clear()
    db_session.get_sessionmaker.cache_clear()
