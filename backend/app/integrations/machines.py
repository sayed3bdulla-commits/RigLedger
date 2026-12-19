"""Reads mining machines directly on the local network. Read-only: only status questions are ever
sent, never a command that changes anything.

  cgminer  - port 4028, the API of Antminers and of firmware built on it, such as GMiner
  iceriver - the status request that IceRiver's own web page makes

The Aleo balance comes from the public chain, through Provable's explorer.
"""

from __future__ import annotations

import json
import re
import socket
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.integrations.base import IntegrationError

CGMINER_PORT = 4028
CGMINER_QUESTIONS = ("summary", "stats", "pools")  # none of these changes anything on the machine
TIMEOUT = 8
MAX_REPLY_BYTES = 1024 * 1024  # a real reply is a few kilobytes
PROBE_TIMEOUT = 3  # adding a machine by its IP: the owner is waiting for the answer
KINDS = ("cgminer", "iceriver")
EXPLORER = "https://api.explorer.provable.com/v1/mainnet/program/credits.aleo/mapping/account"
MICROCREDITS = Decimal(1_000_000)
UNIT_FACTOR = {"": 1, "K": 10**3, "M": 10**6, "G": 10**9, "T": 10**12, "P": 10**15}


@dataclass
class Board:
    index: int
    name: str
    hashrate_hs: Decimal | None = None
    temp_c: Decimal | None = None
    power_w: Decimal | None = None


@dataclass
class Reading:
    hashrate_hs: Decimal
    boards: list[Board]
    fans_rpm: list[int] = field(default_factory=list)
    accepted: int | None = None
    rejected: int | None = None
    stale: int | None = None
    pool: str | None = None
    uptime_seconds: int | None = None
    model: str | None = None


def _dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _highest(text: Any) -> Decimal | None:
    """ "59-69" -> 69: the hottest chip is the one that matters."""
    numbers = re.findall(r"\d+(?:\.\d+)?", str(text))
    return max(Decimal(n) for n in numbers) if numbers else None


def _ask_cgminer(ip: str, command: str, timeout: float = TIMEOUT) -> dict[str, Any]:
    """One question, one reply. The reply is capped at MAX_REPLY_BYTES and the whole exchange at
    `timeout` (each `recv` alone would wait that long again), so a device that keeps sending can't
    grow the process or hold it."""
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection((ip, CGMINER_PORT), timeout=timeout) as s:
            s.sendall(json.dumps({"command": command}).encode())
            data = b""
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise IntegrationError("bad_response", f"{ip}: reply took too long")
                s.settimeout(left)
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > MAX_REPLY_BYTES:
                    raise IntegrationError("bad_response", f"{ip}: reply too large")
    except OSError as exc:
        raise IntegrationError("network", f"{ip}: {type(exc).__name__}") from exc
    try:
        return json.loads(data.replace(b"\x00", b"").decode("utf-8", "replace"))
    except ValueError as exc:
        raise IntegrationError("bad_response", f"{ip}: unreadable reply") from exc


def parse_cgminer(summary: dict[str, Any], stats: dict[str, Any], pools: dict[str, Any]) -> Reading:
    totals = summary.get("SUMMARY")
    totals = totals[0] if isinstance(totals, list) else totals
    if not isinstance(totals, dict):
        raise IntegrationError("bad_response", "no summary")
    detail = next((s for s in stats.get("STATS", []) if "fan_num" in s or "chain_rate1" in s), {})
    boards = []
    n = 1
    while f"chain_rate{n}" in detail:
        rate = _dec(detail[f"chain_rate{n}"])
        temp = _highest(detail.get(f"temp_chip{n}"))
        power = _dec(detail.get(f"chain_consumption{n}"))
        # The firmware lists a slot with nothing in it: all zeros, so it isn't a board at all.
        if rate or temp or power:
            boards.append(
                Board(
                    index=n - 1,
                    name=f"Hashboard {n}",
                    hashrate_hs=rate * 10**9 if rate is not None else None,
                    temp_c=temp,
                    power_w=power,
                )
            )
        n += 1
    fans = [detail[f"fan{i}"] for i in range(1, 9) if isinstance(detail.get(f"fan{i}"), int)]
    active = next((p for p in pools.get("POOLS", []) if p.get("Stratum Active")), None)
    model = next((s.get("Type") for s in stats.get("STATS", []) if s.get("Type")), None)
    rate = _dec(totals.get("GHS 5s"))
    if rate is None:
        raise IntegrationError("bad_response", "no hashrate")
    return Reading(
        hashrate_hs=rate * 10**9,
        boards=boards,
        fans_rpm=fans,
        accepted=totals.get("Accepted"),
        rejected=totals.get("Rejected"),
        stale=totals.get("Stale"),
        pool=active.get("URL") if active else None,
        uptime_seconds=totals.get("Elapsed"),
        model=model,
    )


def read_cgminer(ip: str, timeout: float = TIMEOUT) -> Reading:
    answers = [_ask_cgminer(ip, q, timeout) for q in CGMINER_QUESTIONS]
    return parse_cgminer(*answers)


def _with_unit(text: Any) -> Decimal | None:
    """ "368.58M" -> 368580000 H/s."""
    match = re.fullmatch(r"\s*([\d.]+)\s*([KMGTP]?)\s*", str(text))
    if not match:
        return None
    return Decimal(match[1]) * UNIT_FACTOR[match[2]]


def _uptime(text: Any) -> int | None:
    """ "22:09:00:24" is days, hours, minutes and seconds."""
    parts = str(text).split(":")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return None
    days, hours, minutes, seconds = (int(p) for p in parts)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_iceriver(reply: Any) -> Reading:
    data = reply.get("data") if isinstance(reply, dict) else None
    if not isinstance(data, dict) or reply.get("error") != 0:
        raise IntegrationError("bad_response", "no status in the reply")
    rate = _with_unit(data.get("rtpow"))
    if rate is None:
        raise IntegrationError("bad_response", "no hashrate")
    boards = [
        Board(
            index=i,
            name=f"Hashboard {i + 1}",
            hashrate_hs=_with_unit(b.get("rtpow")),
            temp_c=_highest(f"{b.get('intmp')}-{b.get('outtmp')}"),
        )
        for i, b in enumerate(data.get("boards") or [])
        if isinstance(b, dict)
    ]
    fans = [f for f in data.get("fans") or [] if isinstance(f, int) and f > 0]
    active = next((p for p in data.get("pools") or [] if p.get("connect") == 1), {})
    return Reading(
        hashrate_hs=rate,
        boards=boards,
        fans_rpm=fans,
        accepted=int(active["accepted"]) if "accepted" in active else None,
        rejected=int(active["rejected"]) if "rejected" in active else None,
        pool=active.get("addr"),
        uptime_seconds=_uptime(data.get("runtime")),
    )


def read_iceriver(ip: str, http: httpx.Client, timeout: float = TIMEOUT) -> Reading:
    try:
        response = http.post(f"http://{ip}/user/userpanel", data={"post": 4}, timeout=timeout)
        return parse_iceriver(response.json())
    except (httpx.HTTPError, ValueError) as exc:
        raise IntegrationError("network", f"{ip}: {type(exc).__name__}") from exc


def read(kind: str, ip: str, http: httpx.Client, timeout: float = TIMEOUT) -> Reading:
    if kind == "cgminer":
        return read_cgminer(ip, timeout)
    if kind == "iceriver":
        return read_iceriver(ip, http, timeout)
    raise IntegrationError("bad_response", f"unknown machine kind {kind}")


def probe(ip: str, http: httpx.Client, timeout: float = PROBE_TIMEOUT
          ) -> tuple[str, Reading | None] | None:
    """What answers at `ip`, read-only: cgminer's `summary` on port 4028 first, then IceRiver's
    status request. (kind, its reading when the whole reading worked), or None when neither
    answers."""
    try:
        summary = _ask_cgminer(ip, "summary", timeout)
    except IntegrationError:
        summary = None
    if isinstance(summary, dict) and summary.get("SUMMARY"):
        try:
            return "cgminer", read_cgminer(ip, timeout)
        except IntegrationError:
            return "cgminer", None
    try:
        return "iceriver", read_iceriver(ip, http, timeout)
    except IntegrationError:
        return None


def aleo_balance(address: str, http: httpx.Client) -> Decimal | None:
    """Public credits on the chain, in ALEO. None means the chain has no public balance for it."""
    try:
        response = http.get(f"{EXPLORER}/{address}", timeout=20)
        value = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise IntegrationError("network", f"Aleo explorer: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise IntegrationError("bad_response", f"Aleo explorer: HTTP {response.status_code}")
    if value is None:
        return None
    match = re.fullmatch(r"(\d+)u64", str(value))
    if not match:
        raise IntegrationError("bad_response", "Aleo explorer: unreadable balance")
    return Decimal(match[1]) / MICROCREDITS
