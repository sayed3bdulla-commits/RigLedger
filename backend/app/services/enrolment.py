"""Adding a graphics machine with one code.

The owner makes a code on the panel (a name is optional) and runs the one command it comes with in
the machine's terminal. The install script swaps the code for the machine's own agent token at
`POST /api/agent/enroll`, and the agent then finds the cards and sends their readings. That route
is reachable from the internet, so:

- a code is `secrets.token_urlsafe(24)` (192 bits), kept only as its SHA-256, and used once;
- one code per machine: a new code for the same machine replaces the old one at once, and when the
  new one is used the machine's previous agent token stops working (it is replaced);
- a wrong or used code fails the same way (`invalid_code`);
- failed attempts are limited per client address (`too_many_attempts`), and a success does not
  count against it.

Neither the code nor the token is ever logged or audited.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import Device, EnrollAttempt, TelemetryReading
from app.models.common import DeviceStatus, DeviceType
from app.services import audit
from app.services import devices as device_service
from app.services.audit import AuditContext

FAIL_WINDOW = timedelta(minutes=15)
MAX_FAILURES = 10  # per client address within FAIL_WINDOW
KEEP_ATTEMPTS = timedelta(days=1)
NAME_MAX = 120  # leaves room for " (99)" inside the 128-character column
PLACEHOLDER = "New machine"  # until the machine's host name arrives
UNKNOWN_IP = "unknown"  # every client without a usable address shares one limit


class EnrolError(ValueError):
    """`invalid_code` or `too_many_attempts`; never says whether a code existed."""


class NotGpu(ValueError):
    """A code is for a graphics machine; an ASIC is read by its IP."""


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _new_code() -> str:
    # A leading "-" would read as an option to the install scripts (`-Code -x...` in PowerShell),
    # so such a draw is thrown away; that costs well under a tenth of a bit of the 192.
    while (code := secrets.token_urlsafe(24)).startswith("-"):
        pass
    return code


def free_name(db: Session, wanted: str, keep: int | None = None) -> str:
    """" (2)", " (3)"... after a name already taken, as `cards.rename` does. `keep`: a machine
    whose own name doesn't count as taken (it is the one being renamed)."""
    q = select(Device.name)
    if keep is not None:
        q = q.where(Device.id != keep)
    taken = set(db.scalars(q))
    wanted = wanted.strip()[:NAME_MAX]
    name, copy = wanted, 1
    while name in taken:
        copy += 1
        name = f"{wanted} ({copy})"
    return name


def _stamp_code(device: Device) -> str:
    """A fresh code on the machine; only its hash is kept, and any earlier code stops working."""
    code = _new_code()
    device.enroll_code_hash = hash_secret(code)
    return code


def new_machine(db: Session, ctx: AuditContext, name: str | None) -> tuple[Device, str]:
    """Make a graphics machine and its code. Without a name it is "New machine" (made unique)
    until its host name arrives. Returns the code in plain once; only its hash is kept."""
    wanted = (name or "").strip()[:NAME_MAX]
    device = device_service.create_device(
        db, ctx, name=free_name(db, wanted or PLACEHOLDER), device_type=DeviceType.GPU_RIG)
    device.name_from_host = not wanted
    # Hidden (archived) until its agent connects: a code alone adds nothing to the pages.
    device.status, device.archived_at = DeviceStatus.ARCHIVED, utcnow()
    code = _stamp_code(device)
    db.flush()
    audit.record(db, ctx, "create", "device_enrolment", device.id, None,
                 {"name_from_host": device.name_from_host})
    return device, code


def reissue_code(db: Session, ctx: AuditContext, device: Device) -> str:
    """A new code for a graphics machine, enrolled or not. The old code stops working now; the
    machine's agent token keeps working until the new code is used, which replaces it."""
    if device.device_type is not DeviceType.GPU_RIG:
        raise NotGpu("not_gpu")
    code = _stamp_code(device)
    db.flush()
    audit.record(db, ctx, "update", "device_enrolment", device.id, None, {"new_code": True})
    return code


def _failures(db: Session, ip: str, now: datetime) -> int:
    return db.scalar(select(func.count()).select_from(EnrollAttempt).where(
        EnrollAttempt.ip == ip, EnrollAttempt.ok.is_(False),
        EnrollAttempt.at > now - FAIL_WINDOW)) or 0


def _take_host_name(db: Session, device: Device, hostname: str | None, ctx: AuditContext) -> None:
    host = "".join(ch for ch in (hostname or "") if ch.isprintable()).strip()[:NAME_MAX]
    if not device.name_from_host or not host:
        return
    before = device.name
    device.name = free_name(db, host, keep=device.id)
    device.name_from_host = False
    if device.name != before:
        audit.record(db, ctx, "update", "device", device.id, {"name": before},
                     {"name": device.name})


def enroll(db: Session, code: str, ip: str | None, hostname: str | None) -> tuple[Device, str]:
    """Swap a code for the machine's agent token, once; any token it had before stops working.
    Commits either way, so a failure is counted even though the caller answers with an error."""
    now = utcnow()
    ip = (ip or UNKNOWN_IP)[:64]
    db.execute(delete(EnrollAttempt).where(EnrollAttempt.at < now - KEEP_ATTEMPTS))
    if _failures(db, ip, now) >= MAX_FAILURES:
        db.commit()
        raise EnrolError("too_many_attempts")
    device = db.scalars(
        select(Device).where(Device.enroll_code_hash == hash_secret(code)).with_for_update()
    ).first() if code else None
    waiting = device is not None and device.archived_at is not None and device.enrolled_at is None
    if device is None or (device.archived_at is not None and not waiting):
        db.add(EnrollAttempt(ip=ip, at=now, ok=False))
        db.commit()
        raise EnrolError("invalid_code")
    token = secrets.token_urlsafe(32)
    device.agent_token_hash = hash_secret(token)
    device.enroll_code_hash = None
    device.enrolled_at = now
    if waiting:  # its first connection: the machine shows from now on
        device.status, device.archived_at = DeviceStatus.ACTIVE, None
    db.add(EnrollAttempt(ip=ip, at=now, ok=True))
    ctx = AuditContext(ip_address=None if ip == UNKNOWN_IP else ip, request_id="agent-enrol")
    host = (hostname or "").strip()[:255] or None
    _take_host_name(db, device, host, ctx)
    audit.record(db, ctx, "enrol", "device_enrolment", device.id, None, {"hostname": host})
    db.commit()
    return device, token


_LOOK = object()  # state(): the caller didn't read the machine's latest reading time


def state(db: Session, device: Device, last_reading: datetime | None | object = _LOOK
          ) -> str | None:
    """"waiting" from a code until the machine's first reading after it is used, "done" after
    it, and None for a machine never added with a code. `last_reading`: when its latest reading
    came in (None: never), when the caller already has it."""
    if device.enroll_code_hash is not None:
        return "waiting"
    if last_reading is _LOOK:
        last_reading = db.scalar(select(func.max(TelemetryReading.measured_at)).where(
            TelemetryReading.device_id == device.id))
    if device.enrolled_at is None:
        # Added with a code before round 5 (it kept what it ran on): done once it has read.
        return "done" if device.agent_os is not None and last_reading is not None else None
    seen = last_reading is not None and last_reading >= device.enrolled_at  # type: ignore[operator]
    return "done" if seen else "waiting"
