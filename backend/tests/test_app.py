import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app


def make_client(**overrides) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, app_env="test", **overrides)))


def test_liveness_and_security_headers():
    r = make_client().get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in r.headers


def test_docs_can_be_disabled():
    assert make_client(enable_api_docs=False).get("/api/docs").status_code == 404


def test_allowed_hosts_parsed_from_csv_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", "gpu.example.com, 203.0.113.5")
    assert Settings(_env_file=None).allowed_hosts == ["gpu.example.com", "203.0.113.5"]


class TestProductionGuards:
    good = {
        "app_env": "production",
        "secret_key": "x" * 40,
        "public_base_url": "https://gpu.example.com",
        "allowed_hosts": ["gpu.example.com"],
    }

    def test_valid_production_config(self):
        Settings(_env_file=None, **self.good)

    @pytest.mark.parametrize(
        "override",
        [
            {"secret_key": "dev-secret-key-not-for-production"},
            {"secret_key": "short"},
            {"public_base_url": "http://gpu.example.com"},
            {"allowed_hosts": ["*"]},
        ],
    )
    def test_insecure_production_config_refused(self, override):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{**self.good, **override})

    def test_unknown_timezone_refused(self):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, default_timezone="Mars/Olympus")

    def test_trusted_host_enforced_in_production(self):
        client = TestClient(create_app(Settings(_env_file=None, **self.good)))
        assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 400
        ok = client.get("/api/health", headers={"host": "gpu.example.com"})
        assert ok.status_code == 200
        assert "Strict-Transport-Security" in ok.headers


@pytest.mark.integration
def test_readiness_with_real_database(db_url, use_database):
    settings = use_database(db_url)
    r = TestClient(create_app(settings)).get("/api/health/ready")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "database": "up"}


def test_readiness_reports_database_down(use_database):
    # Port 1 on loopback: nothing listens there, connection is refused immediately.
    settings = use_database("postgresql+psycopg://x:x@127.0.0.1:1/x")
    r = TestClient(create_app(settings)).get("/api/health/ready")
    assert r.status_code == 503 and r.json()["database"] == "down"
