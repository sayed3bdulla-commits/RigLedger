"""The install scripts and agents a new machine downloads, at `/agent/{name}`.

No sign-in: the install command fetches these before the machine has a token, so they carry no
secret. Only the four names below are served, each from a fixed place in the release; nothing in
the request is ever joined to a path. The panel's public address replaces `__PANEL_URL__`.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import PlainTextResponse

from app.api.deps import AppSettings
from app.core.config import Settings

router = APIRouter(tags=["agent"])

PLACEHOLDER = "__PANEL_URL__"
# Served name -> place under the release root (the repository, or /opt/gpu-platform on the rig,
# where scripts/install-native.sh copies them to the same relative places).
AGENT_FILES: dict[str, tuple[str, ...]] = {
    "install.sh": ("deploy", "agent", "install.sh"),
    "install.ps1": ("deploy", "agent", "install.ps1"),
    "gpu-agent.py": ("deploy", "native", "gpu-agent.py"),
    "gpu-agent.ps1": ("scripts", "windows", "gpu-agent.ps1"),
}
# A host name, optionally with a port: anything else stays out of a script that runs as root.
HOST_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?")


def panel_url(settings: Settings) -> str | None:
    """The panel's public address when it is `https://` and a plain host name (with an optional
    port); otherwise `https://` and the first host the panel answers to that is neither a wildcard
    nor this computer's own name (localhost, 127.0.0.1); or None."""
    public = settings.public_base_url.rstrip("/")
    host = public.removeprefix("https://")
    if public.startswith("https://") and HOST_RE.fullmatch(host) and not _local(host):
        return public
    for host in settings.allowed_hosts:
        if host and "*" not in host and not _local(host):
            return f"https://{host}" if HOST_RE.fullmatch(host) else None
    return None


LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"})  # noqa: S104


def _local(host: str) -> bool:
    """This computer's own names: another machine reaching them would reach itself, so they are
    never put in an install command (the placeholder is, for the owner to replace)."""
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return name.lower() in LOCAL_HOSTS or name.lower().endswith(".localhost")


def candidate_roots() -> list[Path]:
    """The release root: three levels above this file's package (backend/app/api -> root). If the
    package was imported from the virtualenv instead, the API's working directory is
    <root>/backend, so its parent is tried too."""
    here = Path(__file__).resolve().parents[3]
    cwd = Path.cwd().resolve().parent
    return [here] if here == cwd else [here, cwd]


@router.get("/agent/{name}", response_class=PlainTextResponse)
def agent_file(name: str, settings: AppSettings) -> PlainTextResponse:
    parts = AGENT_FILES.get(name)
    if parts is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    for root in candidate_roots():
        path = root.joinpath(*parts)
        if path.is_file():
            break
    else:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    # utf-8-sig drops a byte-order mark, which would break `[scriptblock]::Create((irm ...))`.
    text = path.read_text(encoding="utf-8-sig")
    url = panel_url(settings)
    if url:
        text = text.replace(PLACEHOLDER, url)
    # Scripts that run as root: plain text only, never sniffed into anything else.
    return PlainTextResponse(
        text, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
