"""Mining machines (ASICs) read directly on the local network, every minute, at the IP each one
was added with (services/asic.py; `devices.internal_ip`).

machines.list, the list the rig used to keep, is optional now: its lines that aren't in the
database yet (by name or IP) are added on each run, so machines listed before keep being read
with nothing to do. Its watts, wallet, coin and dollars-a-day columns are kept as they come in.

Only what a machine or the public chain really reports is stored. Earnings aren't worked out from
hashrate: a followed wallet's increase counts as money received, and a machine whose pool can't
be read simply has no earnings figure.
"""

from __future__ import annotations

import functools
import ipaddress
import socket
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.integrations import machines as api
from app.integrations.base import IntegrationError, make_client
from app.models import (
    DailyDevicePnl,
    Device,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    IntegrationAccount,
    Platform,
    PlatformSnapshot,
    RevenueRecord,
    SyncRun,
    TelemetryReading,
)
from app.models.common import (
    DeviceType,
    IntegrationStatus,
    MiningRecognition,
    OperatingState,
    PlatformRole,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    SyncStatus,
    TelemetrySource,
)
from app.services import accounting, project
from app.services import devices as device_service
from app.services import settings as cfg_service
from app.services.audit import AuditContext

CTX = AuditContext(user_id=None, ip_address=None, request_id="machines")
CHAIN_EVERY = timedelta(minutes=14)
FROM_THE_START = date(2000, 1, 1)
# The addresses a machine on the owner's network can have: the private ranges, and Tailscale's.
LAN_NETWORKS = tuple(ipaddress.IPv4Network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


# Inside those ranges but never a miner: Docker's default bridge (this very host, seen from a
# container) and Tailscale's own service address. The panel asks a machine at an IP the owner typed,
# so it must not be pointed back at the host or its services.
NOT_A_MACHINE = tuple(ipaddress.IPv4Network(n) for n in ("172.17.0.0/16", "100.100.100.100/32"))


@functools.cache
def own_addresses() -> frozenset[ipaddress.IPv4Address]:
    """This computer's own IPv4 addresses, as its host name resolves (read once)."""
    try:
        names = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return frozenset()
    out = set()
    for *_rest, sockaddr in names:
        try:
            out.add(ipaddress.IPv4Address(sockaddr[0]))
        except ValueError:
            continue
    return frozenset(out)


def lan_ip(text: str | None) -> str | None:
    """The IPv4 address in `text` when it is one a machine on the local network has, else None.
    This computer's own addresses, Docker's bridge and Tailscale's service address are refused."""
    try:
        found = ipaddress.IPv4Address((text or "").strip())
    except ValueError:
        return None
    if not any(found in n for n in LAN_NETWORKS):
        return None
    if any(found in n for n in NOT_A_MACHINE) or found in own_addresses():
        return None
    return str(found)


def parse_list(path: str | Path) -> list[dict[str, str]]:
    """name|kind|ip|wallet|coin|watts|usd a day, one machine per line. A missing file is an
    empty list."""
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3 or not parts[0]:
            continue
        name, kind, ip, *rest = parts
        rows.append(
            {
                "name": name,
                "kind": kind,
                "ip": ip,
                "address": rest[0] if rest else "",
                "coin": rest[1] if len(rest) > 1 else "",
                "watts": rest[2] if len(rest) > 2 else "",
                "usd_per_day": rest[3] if len(rest) > 3 else "",
            }
        )
    return rows


def _lan_platform(db: Session) -> Platform:
    return db.scalars(select(Platform).where(Platform.code == "lan")).one()


def lan_account(db: Session, device: Device, now: datetime) -> IntegrationAccount:
    """The machine's LAN account (where its last reading and followed wallet are kept), linked to
    it; made when missing. Its ip and kind follow the machine's."""
    platform = _lan_platform(db)
    account = db.scalars(
        select(IntegrationAccount)
        .join(DevicePlatformLink,
              DevicePlatformLink.integration_account_id == IntegrationAccount.id)
        .where(IntegrationAccount.platform_id == platform.id,
               DevicePlatformLink.device_id == device.id)
        .order_by(DevicePlatformLink.active_from.desc(), DevicePlatformLink.id.desc())
    ).first()
    if account is None:
        taken = set(db.scalars(select(IntegrationAccount.label).where(
            IntegrationAccount.platform_id == platform.id)))
        label, copy = device.name, 1
        while label in taken:
            copy += 1
            label = f"{device.name} ({copy})"
        account = IntegrationAccount(platform_id=platform.id, label=label, config={})
        db.add(account)
        db.flush()
        db.add(DevicePlatformLink(device_id=device.id, integration_account_id=account.id,
                                  role=PlatformRole.MINING, external_id=label,
                                  active_from=accounting.business_day(db, now)))
        db.flush()
    wanted = {"ip": str(device.internal_ip) if device.internal_ip else None,
              "kind": device.lan_kind}
    config = {**account.config, **{k: v for k, v in wanted.items() if v}}
    for k, v in wanted.items():
        if not v:
            config.pop(k, None)
    if config != account.config:
        account.config = config
    return account


def ip_in_use(db: Session, ip: str, other_than: int | None = None) -> bool:
    """An ASIC still in use already has this IP."""
    q = select(Device.id).where(Device.device_type == DeviceType.ASIC,
                                Device.archived_at.is_(None),
                                Device.internal_ip == cast(ip, INET))
    if other_than is not None:
        q = q.where(Device.id != other_than)
    return db.scalar(q.limit(1)) is not None


def _number(text: str, kind: type) -> Any:
    try:
        return kind(text) if text else None
    except (InvalidOperation, ValueError):
        return None


def import_list(db: Session, rows: list[dict[str, str]], now: datetime) -> list[str]:
    """Adds machines.list lines that aren't in the database yet: no machine has that name or that
    IP (an archived one counts, so nothing the owner put away comes back), and no LAN account
    has that name. A machine already there by name with no IP yet takes the line's IP. Returns
    the names added."""
    platform = _lan_platform(db)
    added = []
    for row in rows:
        ip = lan_ip(row["ip"])
        if ip is None:
            continue
        kind = row["kind"] if row["kind"] in api.KINDS else None
        by_name = db.scalars(select(Device).where(Device.name == row["name"])).first()
        if by_name is not None:
            if (by_name.device_type is DeviceType.ASIC and by_name.internal_ip is None
                    and not ip_in_use(db, ip)):
                by_name.internal_ip, by_name.lan_kind = ip, kind
            continue
        if db.scalar(select(Device.id).where(Device.internal_ip == cast(ip, INET)).limit(1)):
            continue
        if db.scalar(select(IntegrationAccount.id).where(
                IntegrationAccount.platform_id == platform.id,
                IntegrationAccount.label == row["name"]).limit(1)):
            continue
        watts = _number(row.get("watts", ""), int)
        per_day = _number(row.get("usd_per_day", ""), Decimal)
        device = device_service.create_device(
            db, CTX, name=row["name"], device_type=DeviceType.ASIC, internal_ip=ip,
            other_components_cost_usd=ZERO, assembly_cost_usd=ZERO,
            shipping_customs_cost_usd=ZERO,
            notes="Read directly from the machine on the local network.",
        )
        device.lan_kind = kind
        device_service.add_rate(
            db, CTX, device, effective_from=FROM_THE_START,
            # Where the wallet can be read, money arriving there is what counts.
            mining_recognition=(MiningRecognition.WALLET_PAYOUT if row["address"]
                                else MiningRecognition.PLATFORM_REPORTED),
            power_w_mining=watts,
            mining_estimate_usd_per_hour=per_day / 24 if per_day is not None else None,
        )
        account = lan_account(db, device, now)
        account.config = {**account.config,
                          **{k: row[k] for k in ("address", "coin") if row[k]}}
        added.append(device.name)
    db.flush()
    return added


def _store(
    db: Session, account: IntegrationAccount, device_id: int, reading: api.Reading, now: datetime
) -> None:
    fan = max(reading.fans_rpm) if reading.fans_rpm else None
    for board in reading.boards:
        db.add(
            TelemetryReading(
                device_id=device_id,
                gpu_index=board.index,
                measured_at=now,
                source=TelemetrySource.AGENT,
                gpu_temp_c=board.temp_c,
                power_w=board.power_w,
                fan_rpm=fan,
                uptime_seconds=reading.uptime_seconds,
                extra={
                    "name": board.name,
                    "hashrate_hs": str(board.hashrate_hs)
                    if board.hashrate_hs is not None
                    else None,
                },
            )
        )
    db.add(
        DeviceStatusSnapshot(
            integration_account_id=account.id,
            external_id=account.label,
            device_id=device_id,
            captured_at=now,
            state=OperatingState.RUNNING if reading.hashrate_hs > 0 else OperatingState.STOPPED,
            online=True,
            hashrate=reading.hashrate_hs,
            hashrate_unit="H/s",
        )
    )
    last = {
        k: (str(v) if isinstance(v, Decimal) else v)
        for k, v in asdict(reading).items()
        if k not in ("boards", "hashrate_hs")
    }
    account.config = {
        **account.config,
        "last": {**last, "hashrate_hs": str(reading.hashrate_hs), "read_at": now.isoformat()},
    }
    account.status = IntegrationStatus.OK
    account.last_success_at, account.last_error = now, None


def _chain(
    db: Session, account: IntegrationAccount, device_id: int, http: httpx.Client, now: datetime
) -> None:
    """Every increase in the wallet is money received. The starting balance isn't, and neither is a
    withdrawal. It can be excluded like a Clore wallet increase if it was a deposit."""
    address, coin = account.config.get("address"), account.config.get("coin")
    if not address or not coin:
        return
    previous = db.scalars(
        select(PlatformSnapshot)
        .where(
            PlatformSnapshot.integration_account_id == account.id,
            PlatformSnapshot.endpoint == "chain_balance",
        )
        .order_by(PlatformSnapshot.captured_at.desc())
        .limit(1)
    ).first()
    if previous and now - previous.captured_at < CHAIN_EVERY:
        return
    balance = api.aleo_balance(address, http)
    if balance is None:
        return
    run = SyncRun(
        integration_account_id=account.id,
        job="machines.chain",
        started_at=now,
        finished_at=now,
        status=SyncStatus.SUCCESS,
    )
    db.add(run)
    db.flush()
    raw = PlatformSnapshot(
        sync_run_id=run.id,
        integration_account_id=account.id,
        endpoint="chain_balance",
        captured_at=now,
        http_status=200,
        payload={"balance": str(balance)},
    )
    db.add(raw)
    db.flush()
    conv = cfg_service.to_usd(db, balance, coin, now)
    account.config = {
        **account.config,
        "balance": str(balance),
        "balance_usd": str(conv[0]) if conv else None,
        "balance_at": now.isoformat(),
    }
    before = Decimal(previous.payload["balance"]) if previous else None
    if before is None or balance <= before:
        return
    received = balance - before
    worth = cfg_service.to_usd(db, received, coin, now)
    db.add(
        RevenueRecord(
            platform_id=account.platform_id,
            integration_account_id=account.id,
            source_record_id=f"chain:{account.id}:{now.isoformat()}",
            device_id=device_id,
            stream=RevenueStream.MINING,
            nature=RevenueNature.ACTUAL,
            source=RevenueSource.WALLET_PAYOUT,
            period_start=previous.captured_at,
            period_end=now,
            currency=coin,
            gross_amount=received,
            fee_amount=ZERO,
            net_amount=received,
            fx_rate_id=worth[1] if worth else None,
            usd_net_amount=worth[0] if worth else None,
            raw_snapshot_id=raw.id,
            notes="Increase in the wallet's public balance on the chain",
        )
    )


def read_device(device: Device, http: httpx.Client) -> api.Reading:
    """Its reading, by its kind; a machine whose kind isn't known yet is probed, and keeps the
    kind that answered."""
    ip = str(device.internal_ip)
    if device.lan_kind in api.KINDS:
        return api.read(device.lan_kind, ip, http)
    found = api.probe(ip, http, api.TIMEOUT)
    if found is None:
        raise IntegrationError("network", f"{ip}: no cgminer or IceRiver answer")
    device.lan_kind = found[0]
    return found[1] if found[1] is not None else api.read(found[0], ip, http)


def lan_devices(db: Session) -> list[Device]:
    """The ASICs in use with an IP on the local network."""
    return [d for d in db.scalars(select(Device).where(
        Device.device_type == DeviceType.ASIC, Device.archived_at.is_(None),
        Device.internal_ip.is_not(None)).order_by(Device.id))
        if lan_ip(str(d.internal_ip))]


def store_reading(db: Session, device: Device, reading: api.Reading, now: datetime) -> None:
    """A reading taken now (when the machine is added) kept as the timer's would be."""
    _store(db, lan_account(db, device, now), device.id, reading, now)


def read_all(
    db: Session,
    rows: list[dict[str, str]] | None = None,
    now: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, str]:
    """Every ASIC in the database that has an IP, after adding machines.list's new lines (`rows`).
    One machine's failure never stops the others, and shows as that machine being unreachable."""
    now = now or datetime.now(UTC)
    outcome: dict[str, str] = {}
    if rows:
        import_list(db, rows, now)
        db.commit()
    with make_client(transport) as http:
        for device in lan_devices(db):
            account = lan_account(db, device, now)
            try:
                reading = read_device(device, http)
                _store(db, account, device.id, reading, now)
                outcome[device.name] = "ok"
            except IntegrationError as exc:
                account.status, account.last_error = IntegrationStatus.ERROR, str(exc)[:1000]
                account.last_error_at = now
                db.add(
                    DeviceStatusSnapshot(
                        integration_account_id=account.id,
                        external_id=account.label,
                        device_id=device.id,
                        captured_at=now,
                        state=OperatingState.STOPPED,
                        online=False,
                    )
                )
                outcome[device.name] = str(exc)
            try:
                _chain(db, account, device.id, http, now)
            except IntegrationError as exc:
                outcome[f"{device.name} wallet"] = str(exc)
            db.commit()
    project.sync_ownership(db, CTX)
    db.commit()
    return outcome


def _month_income(db: Session, device_id: int) -> Decimal:
    """What it has earned this month, whether or not the pool has confirmed it yet: its coins at
    their worth now (services/coin_value.py)."""
    today = accounting.business_today(db)
    return sum((r.mining_value + r.mining_revenue_unconfirmed for r in db.scalars(
        select(DailyDevicePnl).where(DailyDevicePnl.device_id == device_id,
                                     DailyDevicePnl.day >= today.replace(day=1)))), Decimal(0))


def _month_unconfirmed(db: Session, device_id: int) -> Decimal:
    today = accounting.business_today(db)
    return db.scalar(
        select(func.coalesce(func.sum(DailyDevicePnl.mining_revenue_unconfirmed), 0)).where(
            DailyDevicePnl.device_id == device_id, DailyDevicePnl.day >= today.replace(day=1)
        )
    )


def rated_power(db: Session, device_id: int) -> int | None:
    """The watts entered for an ASIC machine, for showing beside a missing reading."""
    device = db.get(Device, device_id)
    if device is None or device.device_type is not DeviceType.ASIC:
        return None
    rate = cfg_service.device_rate_on(db, device_id, accounting.business_today(db))
    return rate.power_w_mining if rate else None


def _daily_estimate(db: Session, device_id: int) -> Decimal | None:
    rate = cfg_service.device_rate_on(db, device_id, accounting.business_today(db))
    if rate is None or rate.mining_estimate_usd_per_hour is None:
        return None
    return (rate.mining_estimate_usd_per_hour * 24).quantize(Decimal("0.01"))


def summary(db: Session) -> list[dict[str, Any]]:
    platform = db.scalars(select(Platform).where(Platform.code == "lan")).first()
    if platform is None:
        return []
    out = []
    for account in db.scalars(
        select(IntegrationAccount)
        .where(IntegrationAccount.platform_id == platform.id)
        .order_by(IntegrationAccount.id)
    ):
        device_id = db.scalar(
            select(DevicePlatformLink.device_id).where(
                DevicePlatformLink.integration_account_id == account.id
            )
        )
        last_at = db.scalar(
            select(TelemetryReading.measured_at)
            .where(TelemetryReading.device_id == device_id)
            .order_by(TelemetryReading.measured_at.desc())
            .limit(1)
        )
        boards = (
            db.scalars(
                select(TelemetryReading).where(
                    TelemetryReading.device_id == device_id, TelemetryReading.measured_at == last_at
                )
            ).all()
            if last_at
            else []
        )
        temps = [b.gpu_temp_c for b in boards if b.gpu_temp_c is not None]
        power = [b.power_w for b in boards if b.power_w is not None]
        config, last = account.config, account.config.get("last") or {}
        out.append(
            {
                "id": account.id,
                "device_id": device_id,
                "name": account.label,
                "ip": config.get("ip"),
                "ok": account.last_error is None and bool(last),
                "error": account.last_error,
                "hashrate": last.get("hashrate_hs"),
                "temp_c": max(temps) if temps else None,
                "power_w": sum(power) if power else None,
                "rated_power_w": rated_power(db, device_id),
                "estimate_usd_per_day": _daily_estimate(db, device_id),
                "fans_rpm": last.get("fans_rpm") or [],
                "accepted": last.get("accepted"),
                "rejected": last.get("rejected"),
                "stale": last.get("stale"),
                "pool": last.get("pool"),
                "uptime_seconds": last.get("uptime_seconds"),
                "read_at": last.get("read_at"),
                "month_usd": _month_income(db, device_id),
                "month_unconfirmed_usd": _month_unconfirmed(db, device_id),
                "coin": config.get("coin"),
                "address": config.get("address"),
                "balance": config.get("balance"),
                "balance_usd": config.get("balance_usd"),
                "balance_at": config.get("balance_at"),
            }
        )
    return out
