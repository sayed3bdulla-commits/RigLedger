"""The install scripts and agents a new machine downloads: `GET /agent/{name}`.

Reachable from the internet without sign-in, so it serves a fixed list of four files, never a
path made from the request, and none of them carries a secret."""

import re

import pytest
from fastapi.testclient import TestClient

from app.api import agent_files
from app.core.config import Settings
from app.main import create_app

NAMES = ("install.sh", "install.ps1", "gpu-agent.py", "gpu-agent.ps1")


def make_client(**overrides) -> TestClient:
    params = {"app_env": "test", "allowed_hosts": ["gpu.example.com", "127.0.0.1"], **overrides}
    return TestClient(create_app(Settings(_env_file=None, **params)),
                      base_url="http://gpu.example.com")


@pytest.mark.parametrize("name", NAMES)
def test_agent_files_served_without_secrets(name):
    r = make_client().get(f"/agent/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["cache-control"] == "no-store"
    assert "https://" in r.text
    # The token is only ever a variable name in these files, never a value.
    assert not re.search(r"AGENT_TOKEN=[A-Za-z0-9_-]{8,}", r.text)
    assert not r.text.startswith("﻿")


@pytest.mark.parametrize("name", ("install.sh", "install.ps1"))
def test_installers_carry_the_panel_address(name):
    text = make_client().get(f"/agent/{name}").text
    assert "https://gpu.example.com" in text
    assert agent_files.PLACEHOLDER not in text


def test_first_non_wildcard_host_is_used():
    text = make_client(allowed_hosts=["*.example.com", "panel.example.org"]).get(
        "/agent/install.sh").text
    assert "https://panel.example.org" in text and "*.example.com" not in text


def test_public_base_url_is_used_when_https():
    """The panel's public address is what the owner set it to be reached at; ALLOWED_HOSTS is
    only a fallback (its first entry may be a LAN address)."""
    text = make_client(public_base_url="https://panel.example.net/").get(
        "/agent/install.sh").text
    assert "https://panel.example.net" in text and "gpu.example.com" not in text
    settings = Settings(_env_file=None, app_env="test", allowed_hosts=["127.0.0.1"],
                        public_base_url="https://panel.example.net:8443")
    assert agent_files.panel_url(settings) == "https://panel.example.net:8443"


@pytest.mark.parametrize("public", ["http://panel.example.net", "https://panel.example.net/sub",
                                    "https://bad host", "https://", "https://-x;rm -rf /"])
def test_allowed_host_is_the_fallback_for_an_unusable_public_url(public):
    settings = Settings(_env_file=None, app_env="test", public_base_url=public,
                        allowed_hosts=["*.example.com", "gpu.example.com"])
    assert agent_files.panel_url(settings) == "https://gpu.example.com"


def test_placeholder_kept_without_a_usable_host():
    # The installer itself refuses to run when the address is still the placeholder.
    text = make_client(allowed_hosts=["*"]).get("/agent/install.sh").text
    assert agent_files.PLACEHOLDER in text


def test_unknown_agent_file_404():
    client = make_client()
    for name in ("env", "agent.env", "install.bat", "INSTALL.SH", "gpu-agent", "setup-agent.sh"):
        assert client.get(f"/agent/{name}").status_code == 404


def test_path_traversal_404():
    client = make_client()
    for path in ("/agent/..%2fenv", "/agent/..%2f..%2fbackend%2fapp%2fcore%2fconfig.py",
                 "/agent/%2e%2e%2fdeploy%2fagent%2finstall.sh", "/agent/install.sh%00"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert "PANEL_URL" not in r.text


def test_files_are_found_from_the_installed_layout(tmp_path, monkeypatch):
    """On the rig the code runs from /opt/gpu-platform/backend; install-native.sh copies the four
    files to the same relative places under /opt/gpu-platform."""
    for parts in agent_files.AGENT_FILES.values():
        path = tmp_path.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"echo {parts[-1]} __PANEL_URL__\n", encoding="utf-8")
    monkeypatch.setattr(agent_files, "candidate_roots", lambda: [tmp_path])
    r = make_client().get("/agent/gpu-agent.ps1")
    assert r.status_code == 200 and r.text == "echo gpu-agent.ps1 https://gpu.example.com\n"


@pytest.mark.parametrize("name", NAMES)
def test_agent_files_are_never_sniffed(name):
    """Scripts a machine runs as root are served as plain text and must never be taken for
    anything else: the route says so itself, not only the app's middleware."""
    settings = Settings(_env_file=None, app_env="test", allowed_hosts=["gpu.example.com"])
    response = agent_files.agent_file(name, settings)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert make_client().get(f"/agent/{name}").headers["x-content-type-options"] == "nosniff"


def test_the_installers_need_only_the_code():
    """One code, one command: no miner, start command or pool is asked for. On Windows a miner
    to control is optional (-MinerStart, a path run as it is, checked on the PC)."""
    sh = make_client().get("/agent/install.sh").text
    assert 'local code="${1:-}"' in sh and "miner-user" not in sh
    ps = make_client().get("/agent/install.ps1").text
    assert re.search(r"\[Parameter\(Mandatory = \$true\)\]\[string\]\$Code", ps)
    assert "[string]$MinerStart = ''" in ps
    assert re.search(r"Test-Path -LiteralPath \$start -PathType Leaf", ps)
    assert "hour" not in sh.lower() and "hour" not in ps.lower()  # a code doesn't run out


def test_the_windows_agent_controls_no_miner_by_default():
    text = make_client().get("/agent/gpu-agent.ps1").text
    assert "[string]$MinerBat = ''" in text and "$MinerKind = 'none'" in text
    assert "C:\\" not in text  # no miner path built in
