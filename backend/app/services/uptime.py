"""How long each machine has really been working, from its own readings.

A machine counts as working while it keeps reporting. The rig's agent sends a reading every minute,
so a run holds while readings are at most LIVE_GAP apart; a longer silence (no power, no network,
the rig restarting) ends the run one sampling interval after the last reading, and the next reading
starts a new one. A machine with no agent falls back to what its platform said about it (Clore every
15 minutes, or the miner reader every minute), with a wider gap to match and an "offline" report
ending a run at once.

Nothing is assumed for time with no reading: the counter stops in a silence and carries on when the
machine comes back. Two exceptions keep the count true to the machine rather than to the panel: a
silence the machine plainly worked through (it wasn't restarted, and the panel itself received
nothing from anyone, so the panel was down for an update) doesn't end a run, and a reading the rig's
agent made without internet doesn't count as working. Times are the panel's own clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import Device, DeviceStatusSnapshot
from app.services.project import active_projects, machines_now

AGENT_GAP = timedelta(minutes=3)  # the agent reads every minute; one missed reading is allowed
AGENT_SPAN = timedelta(minutes=1)  # what the last reading before a silence speaks for
PLATFORM_GAP = timedelta(minutes=35)  # Clore is read every 15 minutes
PLATFORM_SPAN = timedelta(minutes=15)

# Each silence longer than the gap, with the reading that ended it and how long the machine had
# been up then. A reading the agent marked as made without internet doesn't count as working.
_AGENT_GAPS = text(
    """
    WITH t AS (
        SELECT measured_at AS at, max(uptime_seconds) AS up FROM telemetry_readings
        WHERE device_id = :device AND source = 'agent'
        GROUP BY measured_at
        HAVING NOT bool_or(coalesce(extra->>'internet', 'true') = 'false')
    ), g AS (
        SELECT at, up, lag(at) OVER (ORDER BY at) AS prev FROM t
    )
    SELECT prev, at, up FROM g WHERE prev IS NULL OR at - prev > :gap ORDER BY at
    """
)
_AGENT_LAST = text(
    """
    SELECT max(measured_at) FROM telemetry_readings
    WHERE device_id = :device AND source = 'agent'
      AND coalesce(extra->>'internet', 'true') <> 'false'
    """
)
# When the machine itself last started, from its own clock (the agent sends /proc/uptime).
_AGENT_BOOT = text(
    """
    SELECT measured_at, uptime_seconds FROM telemetry_readings
    WHERE device_id = :device AND source = 'agent' AND uptime_seconds IS NOT NULL
    ORDER BY measured_at DESC LIMIT 1
    """
)
# Was the panel itself working during a silence? Anything else written then says it was.
_PANEL_WORKED = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM telemetry_readings
        WHERE device_id IN (SELECT id FROM devices WHERE id <> :device)
          AND measured_at > :a AND measured_at < :b
    ) OR EXISTS (
        SELECT 1 FROM sync_runs WHERE started_at > :a AND started_at < :b
    )
    """
)

Run = tuple[datetime, datetime]


@dataclass
class Track:
    source: str | None  # "agent", "platform" or None when the machine has never reported
    runs: list[Run]  # first reading to last reading of each unbroken run
    gap: timedelta
    span: timedelta
    last_seen: datetime | None
    cut: frozenset[int] = frozenset()  # runs the platform saw end: their end is known exactly


def _agent_track(db: Session, device_id: int) -> Track | None:
    """Runs from the agent's readings. A silence ends a run unless the machine plainly kept going
    through it: its next reading shows it wasn't restarted (its own uptime reaches back past the
    silence) and nothing at all reached the panel meanwhile, so the panel was the one down, being
    updated or restarted, not the machine or its connection."""
    gaps = db.execute(_AGENT_GAPS, {"device": device_id, "gap": AGENT_GAP}).all()
    if not gaps:
        return None
    last = db.scalar(_AGENT_LAST, {"device": device_id})
    runs: list[list[datetime]] = []
    for prev, at, up in gaps:
        if prev is not None and runs:
            still_up = up is not None and at - timedelta(seconds=up) < prev
            if still_up and not db.scalar(_PANEL_WORKED, {"device": device_id, "a": prev, "b": at}):
                continue  # the same run carries on across the panel's own outage
            runs[-1][1] = prev
        runs.append([at, at])
    runs[-1][1] = last
    return Track("agent", [(a, b) for a, b in runs], AGENT_GAP, AGENT_SPAN, last)


def _platform_track(db: Session, device_id: int) -> Track:
    snaps = db.scalars(
        select(DeviceStatusSnapshot)
        # Only reports that say whether the machine is reachable: a pool's word on mining isn't one
        # (a rented card stops mining while the machine works on).
        .where(DeviceStatusSnapshot.device_id == device_id,
               DeviceStatusSnapshot.online.is_not(None))
        .order_by(DeviceStatusSnapshot.captured_at)
    ).all()
    runs: list[list[datetime]] = []
    cut: set[int] = set()
    last_seen, open_run = None, False
    for snap in snaps:
        at = snap.captured_at
        if not snap.online:
            if open_run:  # seen down: the run ends here, not a sampling interval later
                runs[-1][1] = min(runs[-1][1] + PLATFORM_SPAN, at)
                cut.add(len(runs) - 1)
            open_run = False
            continue
        last_seen = at
        if open_run and at - runs[-1][1] <= PLATFORM_GAP:
            runs[-1][1] = at
        else:
            runs.append([at, at])
            open_run = True
    return Track("platform" if last_seen else None, [(a, b) for a, b in runs], PLATFORM_GAP,
                 PLATFORM_SPAN, last_seen, frozenset(cut))


def _ends(track: Track, now: datetime) -> list[Run]:
    """Each run from its first reading to where it really stopped: now, if the machine is still
    reporting, or one sampling interval after its last reading."""
    out = []
    for i, (start, last) in enumerate(track.runs):
        if i in track.cut:
            end = last  # already cut where the platform said it went down
        elif i == len(track.runs) - 1 and now - last <= track.gap:
            end = now
        else:
            end = min(last + track.span, now)
        out.append((start, max(end, start)))
    return out


def _seconds(runs: list[Run], start: datetime, end: datetime) -> int:
    total = 0.0
    for s, e in runs:
        s, e = max(s, start), min(e, end)
        if e > s:
            total += (e - s).total_seconds()
    return int(total)


def device_uptime(db: Session, device: Device, start: datetime | None, end: datetime,
                  now: datetime) -> dict[str, Any]:
    track = _agent_track(db, device.id) or _platform_track(db, device.id)
    base: dict[str, Any] = {"id": device.id, "name": device.name, "source": track.source}
    if not track.runs:
        return {**base, "online": False, "tracked_from": None, "running_seconds": 0,
                "window_seconds": 0, "down_seconds": 0, "percent": None,
                "run_started_at": None, "stopped_since": None, "stops": 0,
                "longest_run_seconds": 0, "last_seen_at": None, "live_until": None,
                "booted_at": None, "last_stop": None}
    runs = _ends(track, now)
    tracked_from = runs[0][0]
    end = min(end, now)
    begin = max(start or tracked_from, tracked_from)
    window = max(int((end - begin).total_seconds()), 0)
    running = _seconds(runs, begin, end)
    online = runs[-1][1] == now
    # A stop is a run that ended inside the period; one still going, or going on past it, isn't.
    stops = sum(1 for s, e in runs if begin < e < end)
    booted_at = None
    if track.source == "agent":
        boot = db.execute(_AGENT_BOOT, {"device": device.id}).first()
        if boot is not None:
            booted_at = boot[0] - timedelta(seconds=int(boot[1]))
    # The last time it stopped before the run it is in now: when, and for how long.
    last_stop = None
    if online and len(runs) > 1:
        last_stop = {"at": runs[-2][1],
                     "seconds": int((runs[-1][0] - runs[-2][1]).total_seconds())}
    return {
        **base,
        "online": online,
        "tracked_from": tracked_from,
        "running_seconds": running,
        "window_seconds": window,
        "down_seconds": max(window - running, 0),
        "percent": round(running * 100 / window, 1) if window else None,
        "run_started_at": runs[-1][0] if online else None,
        "stopped_since": None if online else runs[-1][1],
        "stops": stops,
        "longest_run_seconds": max(_seconds([r], begin, end) for r in runs),
        "last_seen_at": track.last_seen,
        "booted_at": booted_at,
        "last_stop": last_stop,
        # The page keeps counting between refreshes, but never past the point where a missing
        # reading would have stopped the clock.
        "live_until": track.last_seen + track.gap if online and track.last_seen else None,
    }


def side_uptime(db: Session, kind: str, start: datetime | None, end: datetime,
                now: datetime | None = None) -> dict[str, Any]:
    """Every machine one side's projects hold, with the projects it belongs to."""
    now = now or utcnow()
    held: dict[int, list[str]] = {}
    for project in active_projects(db, kind):
        # The machines it has now, as the projects page lists them: a card moved out or a
        # machine split off keeps its past in the books, not a place in this list.
        for device_id in sorted(machines_now(db, project.id)):
            held.setdefault(device_id, []).append(project.name)
    devices = db.scalars(select(Device).where(Device.id.in_(held or [-1])).order_by(Device.id))
    machines = []
    for device in devices:
        if device.archived_at is not None:
            continue
        machines.append({**device_uptime(db, device, start, end, now),
                         "projects": held[device.id]})
    return {"as_of": now, "machines": machines,
            "gap_seconds": {"agent": int(AGENT_GAP.total_seconds()),
                            "platform": int(PLATFORM_GAP.total_seconds())}}

