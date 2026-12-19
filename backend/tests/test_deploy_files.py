"""The deploy files the panel ships: nginx, systemd units, Docker and the install scripts.

Static checks (no Docker, nginx or systemd here): each guards a fix that is easy to lose again.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.api import agent_files

ROOT = Path(__file__).resolve().parents[2]
NGINX = (ROOT / "deploy/native/gpu-platform.nginx.conf", ROOT / "frontend/deploy/nginx.conf")


def read(rel: str | Path) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def location(conf: str, spec: str) -> str:
    match = re.search(r"location " + re.escape(spec) + r" \{(.*?)\n    \}", conf, re.S)
    assert match, spec
    return match.group(1)


@pytest.mark.parametrize("path", NGINX, ids=lambda p: p.parent.name)
def test_nginx_serves_agent_files_from_the_api(path):
    """Without /agent/ the SPA's index.html came back for install.sh (and was piped into a root
    shell); the API answers 404 for any name it doesn't serve."""
    conf = path.read_text(encoding="utf-8")
    block = location(conf, "/agent/")
    assert "proxy_pass" in block and "limit_except GET HEAD" in block


@pytest.mark.parametrize("path", NGINX, ids=lambda p: p.parent.name)
def test_nginx_limits_the_public_endpoints(path):
    conf = path.read_text(encoding="utf-8")
    assert "limit_req_zone $binary_remote_addr zone=gpu_auth:" in conf
    assert "limit_req_zone $binary_remote_addr zone=gpu_telemetry:" in conf
    for spec in ("= /api/auth/login", "= /api/agent/enroll"):
        assert "limit_req zone=gpu_auth" in location(conf, spec)
    assert "limit_req zone=gpu_telemetry" in location(conf, "= /api/telemetry")
    # Every proxied location still overwrites X-Forwarded-For (set once at server level).
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in conf
    assert "proxy_add_x_forwarded_for" not in conf


def test_docker_image_carries_the_agent_files_where_the_api_looks():
    """The API looks three levels above app/api (agent_files.candidate_roots): with the code in
    /srv/backend that is /srv, so the files must sit under /srv at their repository paths."""
    dockerfile = read("backend/Dockerfile")
    assert "WORKDIR /srv/backend" in dockerfile
    for parts in agent_files.AGENT_FILES.values():
        rel = "/".join(parts)
        dest = "/srv/" + "/".join(parts[:-1]) + "/"
        assert re.search(rf"^COPY .*{re.escape(rel)}.* {re.escape(dest)}$", dockerfile, re.M), rel
        assert f"!{rel}" in read("backend/Dockerfile.dockerignore")
    ignore = read("backend/Dockerfile.dockerignore").splitlines()
    assert ignore[[i for i, line in enumerate(ignore) if not line.startswith("#")][0]] == "*"


def test_compose_runs_the_worker_and_reads_env():
    compose = read("docker-compose.yml")
    assert compose.count("env_file: .env") == 3  # migrate, api, worker
    worker = compose.split("\n  worker:\n", 1)[1].split("\n  web:\n", 1)[0]
    assert "python -m app.worker" in worker and "python -m app.cli read-machines" in worker
    assert "dockerfile: backend/Dockerfile" in compose
    assert "Bahrain" not in compose and "BHD" not in compose


def test_install_script_downloads_only_over_https():
    text = read("deploy/agent/install.sh")
    calls = re.findall(r"\bcurl -[^\n]*", text)
    assert calls and all("--proto '=https' --tlsv1.2" in c for c in calls), calls
    assert "setup-agent" not in text


def test_install_script_on_the_panel_machine_only_writes_the_token():
    text = read("deploy/agent/install.sh")
    assert 'panel_host="$(sed -n' in text
    assert '("PANEL_URL", "http://127.0.0.1:8080"), ("PANEL_HOST", panel_host)' in text
    branch = text.split('if [[ -n $panel_host ]]; then\n    echo "==> turning on', 1)[1]
    branch = branch.split("return 0", 1)[0]
    assert "cat >" not in branch and "gpu-agent.py" not in branch  # no unit, no download


def test_units_keep_secrets_from_the_agent_and_only_the_sync_writes_its_token():
    native = ROOT / "deploy/native"
    agent = (native / "gpu-platform-agent.service").read_text(encoding="utf-8")
    assert "EnvironmentFile=/etc/gpu-platform/env" not in agent
    assert "local-agent.env" in agent and "StateDirectory=gpu-platform" in agent
    for unit in native.glob("*.service"):
        text = unit.read_text(encoding="utf-8")
        # Only the sync hands the panel-host agent its token (services/sync.py).
        is_sync = unit.name == "gpu-platform-sync.service"
        assert ("LOCAL_AGENT_TOKEN_FILE" in text) == is_sync, unit.name
        # The root oneshots (backup via runuser, legacy miner control via docker) stay unsandboxed:
        # they can't be tested without systemd and a lost backup costs more than the hardening.
        if unit.name not in ("gpu-platform-backup.service", "gpu-platform-miner-control.service"):
            assert "NoNewPrivileges=true" in text, unit.name
    assert "LOCAL_AGENT_TOKEN_FILE" not in read("scripts/install-native.sh")
    assert "local-agent.env" in read("scripts/install-native.sh")
    for name in ("api", "sync", "machines"):
        text = (native / f"gpu-platform-{name}.service").read_text(encoding="utf-8")
        assert "SystemCallErrorNumber=EPERM" in text  # a filtered call fails, never kills


def test_old_agent_setup_scripts_are_gone():
    assert not (ROOT / "scripts/setup-agent.sh").exists()
    assert not (ROOT / "scripts/windows/setup-agent.ps1").exists()


def test_production_requirements_hold_no_test_tools():
    prod = read("backend/requirements.lock")
    dev = read("backend/requirements-dev.lock")
    for tool in ("pytest", "ruff", "Pygments", "pluggy", "iniconfig"):
        assert not re.search(rf"^{tool}==", prod, re.M | re.I), tool
        assert re.search(rf"^{tool}==", dev, re.M | re.I), tool
