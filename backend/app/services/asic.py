"""Adding an ASIC = connecting it: a name (optional) and its IP on the local network. The panel asks
the machine what it is, read-only (services/machines.py reads it every minute after that).

The machine is saved whether or not it answers now: it may be off, or on another network than the
panel for the moment. The reply says what was found.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import httpx

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.integrations import machines as api
from app.integrations.base import make_client
from app.models import Device
from app.models.common import DeviceType, MiningRecognition
from app.services import audit, enrolment, machines, project
from app.services import devices as device_service
from app.services.audit import AuditContext


class BadIp(ValueError):
    """Not an IPv4 address on a private network (or Tailscale's)."""


class IpInUse(ValueError):
    """Another ASIC in use has this IP."""


class NotAsic(ValueError):
    """Only an ASIC is read by its IP."""


@dataclass
class Probe:
    reachable: bool
    kind: str | None
    model: str | None
    reading: api.Reading | None


def probe(ip: str, transport: httpx.BaseTransport | None = None) -> Probe:
    """What answers at `ip` (read-only, a few seconds at most)."""
    with make_client(transport) as http:
        found = api.probe(ip, http)
    if found is None:
        return Probe(False, None, None, None)
    kind, reading = found
    return Probe(True, kind, reading.model if reading else None, reading)


def _checked_ip(db, ip: str, other_than: int | None = None) -> str:  # noqa: ANN001
    found = machines.lan_ip(ip)
    if found is None:
        raise BadIp("bad_ip")
    if machines.ip_in_use(db, found, other_than):
        raise IpInUse("ip_in_use")
    return found


def _keep(db, device: Device, found: Probe, now: datetime) -> None:  # noqa: ANN001
    device.lan_kind = found.kind
    machines.lan_account(db, device, now)
    if found.reading is not None:
        machines.store_reading(db, device, found.reading, now)


def add(db, ctx: AuditContext, name: str | None, ip: str,  # noqa: ANN001
        transport: httpx.BaseTransport | None = None) -> tuple[Device, Probe]:
    """Save the ASIC at `ip`. Its name: the one given, else the model it reports, else "ASIC
    <ip>", made unique."""
    ip = _checked_ip(db, ip)
    found = probe(ip, transport)
    model = "".join(ch for ch in (found.model or "") if ch.isprintable()).strip()[:128] or None
    wanted = (name or "").strip() or model or f"ASIC {ip}"
    device = device_service.create_device(
        db, ctx, name=enrolment.free_name(db, wanted), device_type=DeviceType.ASIC,
        internal_ip=ip, model=model,
        other_components_cost_usd=ZERO, assembly_cost_usd=ZERO, shipping_customs_cost_usd=ZERO)
    device_service.add_rate(db, ctx, device, effective_from=machines.FROM_THE_START,
                            mining_recognition=MiningRecognition.PLATFORM_REPORTED)
    _keep(db, device, found, utcnow())
    audit.record(db, ctx, "create", "device_lan", device.id, None,
                 {"ip": ip, "kind": found.kind, "reachable": found.reachable})
    project.sync_ownership(db, ctx)
    db.flush()
    return device, found


def change_ip(db, ctx: AuditContext, device: Device, ip: str,  # noqa: ANN001
              transport: httpx.BaseTransport | None = None) -> Probe:
    """A wrong IP put right: the machine is asked again at the new one."""
    if device.device_type is not DeviceType.ASIC:
        raise NotAsic("not_asic")
    ip = _checked_ip(db, ip, other_than=device.id)
    before = {"ip": str(device.internal_ip) if device.internal_ip else None,
              "kind": device.lan_kind}
    found = probe(ip, transport)
    device.internal_ip = ip
    model = "".join(ch for ch in (found.model or "") if ch.isprintable()).strip()[:128]
    if model and not device.model:
        device.model = model
    _keep(db, device, found, utcnow())
    audit.record(db, ctx, "update", "device_lan", device.id, before,
                 {"ip": ip, "kind": found.kind, "reachable": found.reachable})
    db.flush()
    return found
