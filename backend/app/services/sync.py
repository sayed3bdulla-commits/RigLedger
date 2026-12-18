"""Sync every 15 minutes: platform data -> snapshots, rentals, revenue, payouts; then recompute and
alerts. Kryptex's rewards and payouts are read hourly, its workers and balance every pass.

Rules (GPU.md §5, §16):
- Every raw payload is stored before anything is derived from it.
- Upserts key on source ids, so re-running a pass can't duplicate anything.
- One account's failure never stops the others. A failed pass adds no data and is not "success".
- Clore snapshots give observed intervals and ESTIMATED revenue; actual rental revenue comes from
  increases in the wallet balance, or from imports, which replace them. Kryptex reward-chart and
  payouts are the same money at two stages: both are stored, and accounting recognises one
  (device_rates.mining_recognition).
"""

from __future__ import annotations

import secrets
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.money import COIN_QUANTUM, ZERO, allocate, quantize
from app.core.timeutil import hours_between, utcnow
from app.integrations import clore as clore_api
from app.integrations import kryptex as kryptex_api
from app.integrations import prices
from app.integrations.base import IntegrationError, make_client
from app.models import (
    Device,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    Expense,
    FxRate,
    IntegrationAccount,
    Payout,
    Platform,
    PlatformSnapshot,
    Rental,
    RevenueRecord,
    SyncRun,
)
from app.models.common import (
    DeviceType,
    IntegrationStatus,
    MiningRecognition,
    OperatingState,
    PlatformRole,
    PricePeriodDb,
    RentalEvidence,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    SyncStatus,
)
from app.services import (
    accounting,
    alerts,
    audit,
    distribution,
    enrolment,
    market,
    project,
)
from app.services import devices as device_service
from app.services import settings as cfg_service
from app.services.audit import AuditContext

SYSTEM_CTX = AuditContext(user_id=None, ip_address=None, request_id="sync")
ESTIMATE_MAX_SPAN = timedelta(hours=2)  # a snapshot vouches for at most this much rented time
REFUSAL_BACKOFF = timedelta(hours=6)
RECENT_SHARE = timedelta(minutes=30)  # a worker with a share this recent is mining
RECOMPUTE_DAYS = 7
WALLET_OPENING = "clore-wallet-opening:"
CREDIT_WALK = timedelta(days=RECOMPUTE_DAYS)
CREDIT_LOOKBACK = timedelta(days=3)
CREDIT_QUANTUM = Decimal("0.00000001")
MERGE_MAX_GAP = timedelta(hours=2)
# The automatic pass runs on a timer (deploy/native/gpu-platform-sync.timer: every 15 minutes).
TIMER_MINUTES = 15
KRYPTEX_FULL_EVERY = timedelta(minutes=55)  # rewards and payouts; workers and balance every pass
MANUAL_AGENT_ENV = "/etc/gpu-platform/agent.env"
SYNCED_PLATFORMS = ("clore", "kryptex")
ADVISORY_LOCK = 7420026  # one pass at a time
FROM_THE_START = project.FROM_THE_START
MONTHLY_PREFIX = "monthly:"


@dataclass
class Counts:
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    details: dict[str, Any] = field(default_factory=dict)


def _platform(db: Session, code: str) -> Platform:
    return db.scalars(select(Platform).where(Platform.code == code)).one()


def _raw(
    db: Session,
    run: SyncRun,
    account: IntegrationAccount,
    endpoint: str,
    payload: Any,
    now: datetime,
) -> PlatformSnapshot:
    snap = PlatformSnapshot(
        sync_run_id=run.id,
        integration_account_id=account.id,
        endpoint=endpoint,
        captured_at=now,
        http_status=200,
        payload=payload,
    )
    db.add(snap)
    db.flush()
    return snap


def linked_device(
    db: Session, account_id: int, external_id: str, role: PlatformRole, day: date
) -> int | None:
    return db.scalar(
        select(DevicePlatformLink.device_id).where(
            DevicePlatformLink.integration_account_id == account_id,
            DevicePlatformLink.external_id == external_id,
            DevicePlatformLink.role == role,
            DevicePlatformLink.active_from <= day,
            or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= day),
        )
    )


def account_devices(db: Session, account_id: int, day: date) -> list[int]:
    """Devices linked to any worker of this mining account on `day`."""
    return sorted(
        set(
            db.scalars(
                select(DevicePlatformLink.device_id).where(
                    DevicePlatformLink.integration_account_id == account_id,
                    DevicePlatformLink.role == PlatformRole.MINING,
                    DevicePlatformLink.active_from <= day,
                    or_(
                        DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= day
                    ),
                )
            )
        )
    )


def has_rental_link(db: Session, device_id: int, day: date) -> bool:
    return (
        db.scalar(
            select(DevicePlatformLink.id)
            .where(
                DevicePlatformLink.device_id == device_id,
                DevicePlatformLink.role == PlatformRole.RENTAL,
                DevicePlatformLink.active_from <= day,
                or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= day),
            )
            .limit(1)
        )
        is not None
    )


# ---------------------------------------------------------------- Clore


def _same_contract(rental: Rental, tenant: clore_api.Tenant) -> bool:
    # Not the price: it drifts hour to hour while one renter stays (seen on the live API).
    return (
        rental.currency == tenant.currency
        and rental.rental_type == tenant.rental_type
        and rental.gpu_count == tenant.gpu_count
    )


def _close_rental(rental: Rental, now: datetime) -> None:
    """The rental stopped some time after we last saw it. The announced end is used when it falls
    in that gap; otherwise the last sighting, so hours are never overstated."""
    seen = rental.last_seen_at or rental.started_at
    expected = rental.expected_end_at
    rental.ended_at = expected if expected and seen <= expected <= now else seen
    rental.status = RentalStatus.COMPLETED


def _estimate_revenue(
    db: Session,
    account: IntegrationAccount,
    rental: Rental,
    device_id: int,
    seen_from: datetime,
    now: datetime,
    raw_id: int,
) -> bool:
    start = max(seen_from, now - ESTIMATE_MAX_SPAN)
    source_id = f"clore-est:{rental.id}:{now.isoformat()}"
    if start >= now or rental.price is None:
        return False
    # Actual figures already cover this time: an estimate would only be noise.
    if db.scalar(
        select(RevenueRecord.id)
        .where(
            RevenueRecord.device_id == device_id,
            RevenueRecord.stream == RevenueStream.RENTAL,
            RevenueRecord.nature == RevenueNature.ACTUAL,
            RevenueRecord.source != RevenueSource.PLATFORM_REPORTED,  # wallet credits are lumpy
            RevenueRecord.period_start <= start,
            RevenueRecord.period_end >= now,
        )
        .limit(1)
    ):
        return False
    rate = cfg_service.device_rate_on(db, device_id, now.date())
    fee_percent = rate.rental_fee_percent if rate else ZERO
    gross = quantize(
        rental.price * hours_between(start, now) / Decimal(24), COIN_QUANTUM
    )  # per day
    fee = quantize(gross * fee_percent / Decimal(100), COIN_QUANTUM)
    conv = cfg_service.to_usd(db, gross - fee, rental.currency, now)
    db.add(
        RevenueRecord(
            platform_id=rental.platform_id,
            integration_account_id=account.id,
            source_record_id=source_id,
            device_id=device_id,
            rental_id=rental.id,
            stream=RevenueStream.RENTAL,
            nature=RevenueNature.ESTIMATE,
            source=RevenueSource.RENTAL_SNAPSHOT_ESTIMATE,
            period_start=start,
            period_end=now,
            currency=rental.currency,
            gross_amount=gross,
            fee_amount=fee,
            net_amount=gross - fee,
            fx_rate_id=conv[1] if conv else None,
            usd_net_amount=conv[0] if conv else None,
            raw_snapshot_id=raw_id,
            notes="Estimated from price and observed rented time",
        )
    )
    return True


def _merge_fragments(db: Session, account: IntegrationAccount, server: str) -> None:
    """Joins a rental to the previous one when the server was never seen free between them. Earlier
    versions split a contract whenever its price moved, leaving pieces of no length one sync apart;
    a real new renter has at least one sighting of the server not rented in between."""
    rows = list(
        db.scalars(
            select(Rental)
            .where(
                Rental.integration_account_id == account.id,
                Rental.external_server_id == server,
                Rental.evidence == RentalEvidence.OBSERVED,
            )
            .order_by(Rental.started_at)
        )
    )
    for earlier, later in zip(rows, rows[1:], strict=False):
        if (
            earlier.ended_at is not None
            and later.started_at - earlier.ended_at <= MERGE_MAX_GAP
            and earlier.currency == later.currency
            and earlier.gpu_count == later.gpu_count
            and not db.scalar(
                select(DeviceStatusSnapshot.id)
                .where(
                    DeviceStatusSnapshot.integration_account_id == account.id,
                    DeviceStatusSnapshot.external_id == server,
                    DeviceStatusSnapshot.captured_at > earlier.ended_at,
                    DeviceStatusSnapshot.captured_at < later.started_at,
                    DeviceStatusSnapshot.state != OperatingState.RENTED,
                )
                .limit(1)
            )
        ):
            later.started_at, later.first_seen_at = earlier.started_at, earlier.first_seen_at
            later.device_id = later.device_id or earlier.device_id
            for rec in db.scalars(
                select(RevenueRecord).where(RevenueRecord.rental_id == earlier.id)
            ):
                rec.rental_id = later.id
            db.delete(earlier)
            db.flush()


def _eligible_device(
    db: Session, account: IntegrationAccount, role: PlatformRole, hint: str
) -> Device | None:
    """The device a new server or worker obviously belongs to: for a miner, the one its worker name
    already mines under another address of the same coin (a rig moved to a new address keeps its
    worker name); else the only one without this kind of link, or a new one if there are none, or
    if every device already has its own server. With several candidates the user chooses."""
    if role is PlatformRole.MINING:
        same = _same_worker_elsewhere(db, account, hint)
        if same is not None:
            return same
        # A worker named after its card ("rig4080"): the one machine holding that card.
        from app.services import card_machines  # imports accounting, which imports this

        named = card_machines.device_for_worker(db, hint, utcnow().date())
        if named is not None:
            return named
    devices = list(db.scalars(select(Device).where(Device.archived_at.is_(None))))
    linked = set(
        db.scalars(
            select(DevicePlatformLink.device_id).where(
                DevicePlatformLink.integration_account_id == account.id,
                DevicePlatformLink.role == role,
            )
        )
    )
    free = [d for d in devices if d.id not in linked]
    if not devices or (not free and role is PlatformRole.RENTAL):
        base = hint.strip()[:60] or "Rig"
        names = {d.name for d in db.scalars(select(Device))}
        name = base
        copy = 1
        while name in names:
            copy += 1
            name = f"{base} ({copy})"
        device = device_service.create_device(
            db,
            SYSTEM_CTX,
            name=name,
            device_type=DeviceType.GPU_RIG,
            other_components_cost_usd=ZERO,
            assembly_cost_usd=ZERO,
            shipping_customs_cost_usd=ZERO,
            notes="Created automatically from the platform. Add its costs here.",
        )
        # Clore's published base fee, so estimates aren't overstated. Editable on the device.
        device_service.add_rate(
            db,
            SYSTEM_CTX,
            device,
            effective_from=FROM_THE_START,
            rental_fee_percent=Decimal(10),
            mining_recognition=MiningRecognition.PLATFORM_REPORTED,
        )
        return device
    return free[0] if len(free) == 1 else None


def _same_worker_elsewhere(db: Session, account: IntegrationAccount, worker: str
                           ) -> Device | None:
    """The one device this worker name is linked to now under another account of the same coin
    (the owner moved a rig to a new address on 2026-12-02 and its worker stayed unlinked). None
    when there is none, or more than one: two rigs may share a name."""
    coin = str(account.config.get("coin", "")).lower()
    if not coin:
        return None
    others = [a.id for a in db.scalars(select(IntegrationAccount).where(
        IntegrationAccount.platform_id == account.platform_id,
        IntegrationAccount.id != account.id))
        if str(a.config.get("coin", "")).lower() == coin]
    today = utcnow().date()
    devices = set(db.scalars(select(DevicePlatformLink.device_id).where(
        DevicePlatformLink.integration_account_id.in_(others or [-1]),
        DevicePlatformLink.external_id == worker,
        DevicePlatformLink.role == PlatformRole.MINING,
        or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today))))
    if len(devices) != 1:
        return None
    device = db.get(Device, devices.pop())
    return device if device is not None and device.archived_at is None else None


def auto_link(
    db: Session,
    account: IntegrationAccount,
    external: str,
    role: PlatformRole,
    hint: str,
    now: datetime,
) -> int | None:
    """Links once. A link someone ended by hand is never recreated."""
    if db.scalar(
        select(DevicePlatformLink.id)
        .where(
            DevicePlatformLink.integration_account_id == account.id,
            DevicePlatformLink.external_id == external,
            DevicePlatformLink.role == role,
        )
        .limit(1)
    ):
        return None
    device = _eligible_device(db, account, role, hint)
    if device is None:
        return None
    first = db.scalar(
        select(func.min(DeviceStatusSnapshot.captured_at)).where(
            DeviceStatusSnapshot.integration_account_id == account.id,
            DeviceStatusSnapshot.external_id == external,
        )
    )
    link = DevicePlatformLink(
        device_id=device.id,
        integration_account_id=account.id,
        role=role,
        external_id=external,
        active_from=(first or now).date(),
    )
    db.add(link)
    db.flush()
    backfill_links(db, link)
    return device.id


def _wallet_balances(payload: Any) -> dict[str, Decimal]:
    wallets = payload.get("wallets") if isinstance(payload, dict) else None
    out: dict[str, Decimal] = {}
    for w in wallets if isinstance(wallets, list) else []:
        if isinstance(w, dict) and isinstance(w.get("name"), str):
            balance = clore_api.to_decimal(w.get("balance"))
            if balance is not None:
                out[clore_api.currency_code(w["name"])] = balance
    return out


def _credit_shares(
    db: Session, account: IntegrationAccount, start: datetime, end: datetime, day: date
) -> dict[int | None, Decimal]:
    """Which devices a wallet increase belongs to. The wallet is one per account, so with several
    machines it follows what each contract was due in that time, or equally if none ran."""
    linked = sorted(
        set(
            db.scalars(
                select(DevicePlatformLink.device_id).where(
                    DevicePlatformLink.integration_account_id == account.id,
                    DevicePlatformLink.role == PlatformRole.RENTAL,
                    DevicePlatformLink.active_from <= day,
                    or_(
                        DevicePlatformLink.active_to.is_(None),
                        DevicePlatformLink.active_to >= day,
                    ),
                )
            )
        )
    )
    if len(linked) <= 1:
        return {linked[0] if linked else None: Decimal(1)}
    # Contracts running at that time first; Clore may also pay out after a contract has ended.
    for since in (start, start - CREDIT_LOOKBACK):
        weights = dict.fromkeys(linked, ZERO)
        for rental in db.scalars(
            select(Rental).where(
                Rental.device_id.in_(linked),
                Rental.started_at < end,
                or_(Rental.ended_at.is_(None), Rental.ended_at > since),
            )
        ):
            begin, stop = max(rental.started_at, since), min(rental.ended_at or end, end)
            if stop > begin and rental.price and rental.currency:
                due = rental.price * hours_between(begin, stop) / Decimal(24)
                conv = cfg_service.to_usd(db, due, rental.currency, end)
                weights[rental.device_id] += conv[0] if conv else ZERO
        if any(weights.values()):
            return {k: v for k, v in weights.items() if v > 0}
    return dict.fromkeys(linked, Decimal(1))


def _wallet_opening(db: Session, account: IntegrationAccount, now: datetime, c: Counts) -> None:
    """What was in the wallet at the first reading is income too, by the owner's decision: that
    money came from the rented machine before the panel was watching. It's counted once, at that
    moment, and each later increase is counted on top, so together they add up to the wallet."""
    first = db.scalars(
        select(PlatformSnapshot)
        .where(
            PlatformSnapshot.integration_account_id == account.id,
            PlatformSnapshot.endpoint == "wallets",
        )
        .order_by(PlatformSnapshot.captured_at)
        .limit(1)
    ).first()
    if first is None:
        return
    at = first.captured_at.astimezone(UTC)
    shares = _credit_shares(db, account, at, at, at.date())
    if None in shares:
        return  # no machine to give it to yet
    device_id = max(shares, key=lambda k: shares[k])
    for currency, balance in _wallet_balances(first.payload).items():
        source_id = f"{WALLET_OPENING}{account.id}:{currency}"
        if balance <= 0 or db.scalar(
            select(RevenueRecord.id).where(RevenueRecord.source_record_id == source_id)
        ):
            continue
        conv = cfg_service.to_usd(db, balance, currency, at) or cfg_service.to_usd(
            db, balance, currency, now
        )
        db.add(
            RevenueRecord(
                platform_id=account.platform_id,
                integration_account_id=account.id,
                source_record_id=source_id,
                device_id=device_id,
                stream=RevenueStream.RENTAL,
                nature=RevenueNature.ACTUAL,
                source=RevenueSource.MANUAL_ADJUSTMENT,
                period_start=at,
                period_end=at,
                currency=currency,
                gross_amount=balance,
                fee_amount=ZERO,
                net_amount=balance,
                fx_rate_id=conv[1] if conv else None,
                usd_net_amount=conv[0] if conv else None,
                raw_snapshot_id=first.id,
                notes="Clore balance at the first reading",
            )
        )
        c.inserted += 1
    db.flush()


def _wallet_credits(db: Session, account: IntegrationAccount, now: datetime, c: Counts) -> None:
    """Clore has no earnings history API, but money arriving in the host's wallet is real money.
    Each increase is recorded as actual rental revenue, and withdrawals are ignored. A deposit that
    isn't rental income can be excluded on the Rentals page.

    Walks recent readings rather than only the latest two, so an increase seen before its device
    was linked still reaches the books. Source ids keep this from counting anything twice."""
    snaps = list(
        db.scalars(
            select(PlatformSnapshot)
            .where(
                PlatformSnapshot.integration_account_id == account.id,
                PlatformSnapshot.endpoint == "wallets",
                PlatformSnapshot.captured_at >= now - CREDIT_WALK,
            )
            .order_by(PlatformSnapshot.captured_at)
        )
    )
    prefix = f"clore-wallet:{account.id}:"
    existing: dict[str, list[RevenueRecord]] = {}
    for row in db.scalars(
        select(RevenueRecord).where(RevenueRecord.source_record_id.like(prefix + "%"))
    ):
        existing.setdefault(row.source_record_id.partition(":d")[0], []).append(row)
    for previous, current in zip(snaps, snaps[1:], strict=False):
        before = _wallet_balances(previous.payload)
        at = current.captured_at.astimezone(UTC)
        for currency, balance in _wallet_balances(current.payload).items():
            credit = balance - before.get(currency, balance)
            if credit <= 0:
                continue
            source_id = f"{prefix}{currency}:{at.isoformat()}"
            shares = _credit_shares(db, account, previous.captured_at, at, at.date())
            rows = existing.get(source_id, [])
            if rows:
                waiting = all(r.device_id is None and r.superseded_by_id is None for r in rows)
                if not waiting or None in shares:
                    continue
                for row in rows:  # seen before its device existed: book it properly now
                    db.delete(row)
                db.flush()
            parts = (
                dict.fromkeys(shares, credit)
                if len(shares) == 1
                else allocate(
                    credit.quantize(CREDIT_QUANTUM, rounding=ROUND_DOWN),
                    shares,
                    quantum=CREDIT_QUANTUM,
                )
            )
            for device_id, amount in parts.items():
                conv = cfg_service.to_usd(db, amount, currency, at)
                db.add(
                    RevenueRecord(
                        platform_id=account.platform_id,
                        integration_account_id=account.id,
                        source_record_id=(
                            source_id if len(parts) == 1 else f"{source_id}:d{device_id}"
                        ),
                        device_id=device_id,
                        stream=RevenueStream.RENTAL,
                        nature=RevenueNature.ACTUAL,
                        source=RevenueSource.PLATFORM_REPORTED,
                        period_start=previous.captured_at,
                        period_end=at,
                        currency=currency,
                        gross_amount=amount,
                        fee_amount=ZERO,
                        net_amount=amount,
                        fx_rate_id=conv[1] if conv else None,
                        usd_net_amount=conv[0] if conv else None,
                        raw_snapshot_id=current.id,
                        notes="Increase in the Clore wallet balance",
                    )
                )
                c.inserted += 1


def _sync_clore_rentals(
    db: Session,
    account: IntegrationAccount,
    server: clore_api.ServerState,
    device_id: int | None,
    now: datetime,
    raw_id: int,
    c: Counts,
) -> None:
    platform_id = account.platform_id
    _merge_fragments(db, account, server.name)
    open_rows = list(
        db.scalars(
            select(Rental).where(
                Rental.integration_account_id == account.id,
                Rental.external_server_id == server.name,
                Rental.status == RentalStatus.ACTIVE,
            )
        )
    )
    matched: set[int] = set()
    for tenant in server.tenants if server.is_rented else []:
        rental = next(
            (r for r in open_rows if r.id not in matched and _same_contract(r, tenant)), None
        )
        if rental is None:
            rental = Rental(
                platform_id=platform_id,
                integration_account_id=account.id,
                source_record_id=(
                    f"clore:{account.id}:{server.name}:{now.isoformat()}:"
                    f"{tenant.currency}:{tenant.price_per_day}"
                ),
                device_id=device_id,
                external_server_id=server.name,
                started_at=now,
                expected_end_at=tenant.ends_at,
                rental_type=tenant.rental_type,
                status=RentalStatus.ACTIVE,
                evidence=RentalEvidence.OBSERVED,
                currency=tenant.currency,
                price=tenant.price_per_day,
                price_period=PricePeriodDb.DAY,
                gpu_count=tenant.gpu_count,
                first_seen_at=now,
                last_seen_at=now,
                notes="Start is when first observed; the true start may be up to an hour earlier",
            )
            db.add(rental)
            db.flush()
            c.inserted += 1
        else:
            seen_from = rental.last_seen_at or rental.started_at
            rental.last_seen_at = now
            rental.price = tenant.price_per_day
            rental.expected_end_at = tenant.ends_at or rental.expected_end_at
            rental.device_id = rental.device_id or device_id
            c.updated += 1
            if rental.device_id and _estimate_revenue(
                db, account, rental, rental.device_id, seen_from, now, raw_id
            ):
                c.inserted += 1
        matched.add(rental.id)
    for rental in open_rows:
        if rental.id not in matched:
            _close_rental(rental, now)
            c.updated += 1


def sync_clore(
    db: Session,
    account: IntegrationAccount,
    run: SyncRun,
    client: clore_api.CloreClient,
    now: datetime,
) -> Counts:
    c = Counts()
    payload = client.my_servers()
    raw = _raw(db, run, account, "my_servers", payload, now)
    servers = payload.get("servers") if isinstance(payload, dict) else None
    if not isinstance(servers, list):
        raise IntegrationError("bad_response", "Clore my_servers: no servers list")
    c.fetched = len(servers)
    rental_policy: dict[int, list[bool]] = {}
    for item in servers:
        if not isinstance(item, dict):
            c.skipped += 1
            continue
        rented_hint = item.get("rental_state") in ("partial", "full") or bool(
            item.get("rented_gpus")
        )
        config = None
        if rented_hint and isinstance(item.get("name"), str):
            config = client.server_config(item["name"])
            _raw(db, run, account, f"server_config:{item['name']}", config, now)
        server = clore_api.parse_server(item, config)
        device_id = linked_device(db, account.id, server.name, PlatformRole.RENTAL, now.date())
        if device_id is None:
            specs = item.get("specs") if isinstance(item.get("specs"), dict) else {}
            gpu = specs.get("gpu") if isinstance(specs.get("gpu"), str) else ""
            device_id = auto_link(
                db, account, server.name, PlatformRole.RENTAL, gpu or server.name, now
            )
        state = (
            OperatingState.STOPPED
            if server.online is False
            else OperatingState.RENTED
            if server.is_rented
            else OperatingState.LISTED
        )
        if device_id is not None:
            rental_policy.setdefault(device_id, []).append(
                server.online is True and not server.is_rented)
        db.add(
            DeviceStatusSnapshot(
                integration_account_id=account.id,
                external_id=server.name,
                device_id=device_id,
                captured_at=now,
                state=state,
                online=server.online,
                rented_gpus=server.rented_gpus,
                total_gpus=server.total_gpus,
                rental_ends_at=server.ends_at,
                price_per_day=server.price_per_day,
                raw_snapshot_id=raw.id,
            )
        )
        c.inserted += 1
        _sync_clore_rentals(db, account, server, device_id, now, raw.id, c)
    for device_id, available_states in rental_policy.items():
        device = db.get(Device, device_id)
        if device is None or device.mining_mode != "automatic":
            continue
        # Fail closed: mine only when every linked Clore server is confirmed online and unrented.
        wanted = all(available_states)
        if device.mining_wanted != wanted:
            audit.record(db, SYSTEM_CTX, "update", "device_mining_auto", device.id,
                         {"mining_wanted": device.mining_wanted},
                         {"mining_wanted": wanted, "reason": "Clore availability"})
            device.mining_wanted = wanted
    _raw(db, run, account, "wallets", client.wallets(), now)
    _wallet_opening(db, account, now, c)
    _wallet_credits(db, account, now, c)
    return c


# ---------------------------------------------------------------- Kryptex


def _upsert_reward(
    db: Session,
    account: IntegrationAccount,
    coin: str,
    day: date,
    amount: Decimal,
    raw_id: int,
    now: datetime,
    c: Counts,
) -> None:
    source_id = f"kryptex:{account.id}:reward:{day.isoformat()}"
    row = db.scalars(
        select(RevenueRecord).where(
            RevenueRecord.platform_id == account.platform_id,
            RevenueRecord.source_record_id == source_id,
        )
    ).first()
    devices = account_devices(db, account.id, day)
    device_id = devices[0] if len(devices) == 1 else None
    if len(devices) > 1:
        c.details["reward_unattributed"] = "account linked to more than one device"
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    end = start + timedelta(days=1)
    conv = cfg_service.to_usd(db, amount, coin, min(end, now))
    if row is None:
        db.add(
            RevenueRecord(
                platform_id=account.platform_id,
                integration_account_id=account.id,
                source_record_id=source_id,
                device_id=device_id,
                stream=RevenueStream.MINING,
                nature=RevenueNature.ACTUAL,
                source=RevenueSource.PLATFORM_REPORTED,
                period_start=start,
                period_end=end,
                currency=coin,
                gross_amount=amount,
                fee_amount=ZERO,
                net_amount=amount,
                fx_rate_id=conv[1] if conv else None,
                usd_net_amount=conv[0] if conv else None,
                raw_snapshot_id=raw_id,
                notes="Pool-credited reward (net of the pool fee)",
            )
        )
        c.inserted += 1
    elif (
        row.gross_amount != amount
        or row.device_id != device_id
        or (conv and row.usd_net_amount is None)
    ):
        # The running day's reward grows until the day ends.
        row.gross_amount = row.net_amount = amount
        row.device_id = device_id
        row.fx_rate_id, row.usd_net_amount = (conv[1], conv[0]) if conv else (None, None)
        row.raw_snapshot_id = raw_id
        c.updated += 1
    else:
        c.skipped += 1


def _upsert_payout(
    db: Session,
    account: IntegrationAccount,
    coin: str,
    item: dict[str, Any],
    raw_id: int,
    c: Counts,
) -> None:
    amount = kryptex_api.to_decimal(item.get("received"))
    paid_at = kryptex_api.parse_time(item.get("date"))
    if amount is None or amount <= 0 or paid_at is None:
        c.skipped += 1
        return
    source_id = f"kryptex:{account.id}:{kryptex_api.payout_id(item)}"
    payout = db.scalars(
        select(Payout).where(
            Payout.platform_id == account.platform_id, Payout.source_record_id == source_id
        )
    ).first()
    conv = cfg_service.to_usd(db, amount, coin, paid_at)
    if payout is not None:
        payout.status = str(item.get("status"))[:32] if item.get("status") is not None else None
        c.skipped += 1
        return
    payout = Payout(
        platform_id=account.platform_id,
        integration_account_id=account.id,
        source_record_id=source_id,
        coin=coin,
        amount=amount,
        paid_at=paid_at,
        txid=str(item["txid"])[:255] if item.get("txid") else None,
        status=str(item.get("status"))[:32] if item.get("status") is not None else None,
        fx_rate_id=conv[1] if conv else None,
        usd_amount=conv[0] if conv else None,
    )
    db.add(payout)
    db.flush()
    devices = account_devices(db, account.id, paid_at.date())
    db.add(
        RevenueRecord(
            platform_id=account.platform_id,
            integration_account_id=account.id,
            source_record_id=f"{source_id}:payout",
            device_id=devices[0] if len(devices) == 1 else None,
            stream=RevenueStream.MINING,
            nature=RevenueNature.ACTUAL,
            source=RevenueSource.WALLET_PAYOUT,
            period_start=paid_at,
            period_end=paid_at,
            currency=coin,
            gross_amount=amount,
            fee_amount=ZERO,
            net_amount=amount,
            fx_rate_id=conv[1] if conv else None,
            usd_net_amount=conv[0] if conv else None,
            payout_id=payout.id,
            raw_snapshot_id=raw_id,
        )
    )
    c.inserted += 1


def _estimate_from_balance(
    db: Session,
    account: IntegrationAccount,
    coin: str,
    previous: PlatformSnapshot | None,
    balance: Any,
    now: datetime,
    raw_id: int,
    c: Counts,
) -> None:
    """The pool only reports daily rewards later, but its pending balance grows as the machine
    earns. That growth counts as today's mining, marked unconfirmed, until the reward arrives and
    takes its place. A drop is a payout, and the first reading is only a starting point."""
    if previous is None or not isinstance(previous.payload, dict) or not isinstance(balance, dict):
        return
    before = kryptex_api.to_decimal(previous.payload.get("total"))
    after = kryptex_api.to_decimal(balance.get("total"))
    if before is None or after is None or after <= before:
        return
    earned = after - before
    devices = account_devices(db, account.id, now.date())
    conv = cfg_service.to_usd(db, earned, coin, now)
    db.add(
        RevenueRecord(
            platform_id=account.platform_id,
            integration_account_id=account.id,
            source_record_id=f"kryptex:{account.id}:balance:{now.isoformat()}",
            device_id=devices[0] if len(devices) == 1 else None,
            stream=RevenueStream.MINING,
            nature=RevenueNature.ESTIMATE,
            source=RevenueSource.HASHRATE_ESTIMATE,
            period_start=previous.captured_at,
            period_end=now,
            currency=coin,
            gross_amount=earned,
            fee_amount=ZERO,
            net_amount=earned,
            fx_rate_id=conv[1] if conv else None,
            usd_net_amount=conv[0] if conv else None,
            raw_snapshot_id=raw_id,
            notes="Growth of the pool's pending balance",
        )
    )
    c.inserted += 1


def sync_kryptex(
    db: Session,
    account: IntegrationAccount,
    run: SyncRun,
    client: kryptex_api.KryptexClient,
    now: datetime,
    full: bool = True,
) -> Counts:
    c = Counts()
    coin = str(account.config["coin"]).upper()
    previous = db.scalars(
        select(PlatformSnapshot)
        .where(
            PlatformSnapshot.integration_account_id == account.id,
            PlatformSnapshot.endpoint == "balance",
        )
        .order_by(PlatformSnapshot.captured_at.desc())
        .limit(1)
    ).first()
    balance = client.balance()
    raw = _raw(db, run, account, "balance", balance, now)
    _estimate_from_balance(db, account, coin, previous, balance, now, raw.id, c)

    if full:
        chart = client.reward_chart()
        raw = _raw(db, run, account, "reward-chart", chart, now)
        c.fetched += len(chart)
        for point in chart:
            day, amount = kryptex_api.reward_day(point), kryptex_api.to_decimal(point.get("reward"))
            if day is None or amount is None or amount < 0:
                c.skipped += 1
                continue
            _upsert_reward(db, account, coin, day, amount, raw.id, now, c)

        known = {
            s.removeprefix(f"kryptex:{account.id}:")
            for s in db.scalars(
                select(Payout.source_record_id).where(Payout.integration_account_id == account.id)
            )
        }
        payouts = client.payouts(known)
        raw = _raw(db, run, account, "payouts", payouts, now)
        c.fetched += len(payouts)
        for item in payouts:
            _upsert_payout(db, account, coin, item, raw.id, c)

        # Only for checking earnings against the network, so a bad reply costs nothing else. A
        # refusal still stops the run: the site bans addresses that keep asking.
        try:
            _raw(db, run, account, "pool-info", client.pool_info(), now)
        except IntegrationError as exc:
            if exc.kind == "blocked":
                raise
            c.details["pool_info"] = str(exc)

    workers = client.workers()
    raw = _raw(db, run, account, "workers", workers, now)
    c.fetched += len(workers)
    unit = account.config.get("hashrate_unit") or kryptex_api.HASHRATE_UNIT
    for w in workers:
        name = w.get("worker")
        if not isinstance(name, str):
            c.skipped += 1
            continue
        device_id = linked_device(db, account.id, name, PlatformRole.MINING, now.date())
        if device_id is None:
            device_id = auto_link(db, account, name, PlatformRole.MINING, name, now)
        rate = kryptex_api.hashrate_of(w)
        last = kryptex_api.parse_time(w.get("last_share"))
        mining = bool(rate and rate > 0 and last and now - last <= RECENT_SHARE)
        # A rental host's miner idles by design while rented or unlisted: Clore speaks for that
        # device's state, and a stopped worker says nothing about it being down.
        if not mining and device_id and has_rental_link(db, device_id, now.date()):
            device_id = None
        db.add(
            DeviceStatusSnapshot(
                integration_account_id=account.id,
                external_id=name,
                device_id=device_id,
                captured_at=now,
                state=OperatingState.RUNNING if mining else OperatingState.STOPPED,
                hashrate=rate,
                hashrate_unit=unit,
                raw_snapshot_id=raw.id,
            )
        )
        c.inserted += 1
    return c


# ---------------------------------------------------------------- prices


def currencies_in_use(db: Session) -> dict[str, str]:
    """{currency: CoinGecko id} for what the books hold or will hold."""
    codes = set(db.scalars(select(RevenueRecord.currency).distinct()))
    codes |= set(db.scalars(select(Rental.currency).where(Rental.currency.is_not(None)).distinct()))
    if db.scalar(
        select(IntegrationAccount.id).join(Platform).where(Platform.code == "clore").limit(1)
    ):
        codes |= {"CLORE", "BTC"}  # to value the wallet balances
    ids = {c: prices.COIN_IDS[c] for c in codes if c in prices.COIN_IDS and c != "USD"}
    for account in db.scalars(select(IntegrationAccount)):
        coin = account.config.get("coin")
        if coin:
            code = str(coin).upper()
            coin_id = account.config.get("price_id") or prices.COIN_IDS.get(code)
            if coin_id:
                ids[code] = coin_id
    return ids


def store_rate(db: Session, code: str, rate: Decimal, as_of: datetime) -> None:
    exists = db.scalar(
        select(FxRate.id).where(
            FxRate.base == code,
            FxRate.quote == "USD",
            FxRate.as_of == as_of,
            FxRate.source == prices.SOURCE,
        )
    )
    if not exists:
        db.add(FxRate(base=code, quote="USD", rate=rate, as_of=as_of, source=prices.SOURCE))


def sync_prices(db: Session, http: httpx.Client, now: datetime) -> dict[str, Any]:
    ids = currencies_in_use(db)
    rates = prices.current(http, ids)
    for code, rate in rates.items():
        store_rate(db, code, rate, now)
    # Rewards reach back 31 days; those days need the price of their own time.
    for code, coin_id in ids.items():
        have_old = db.scalar(
            select(FxRate.id)
            .where(
                FxRate.base == code,
                FxRate.quote == "USD",
                FxRate.source == prices.SOURCE,
                FxRate.as_of < now - timedelta(days=25),
            )
            .limit(1)
        )
        if not have_old:
            for as_of, rate in prices.daily_history(http, coin_id, 32):
                store_rate(db, code, rate, as_of)
    db.flush()
    return {"priced": sorted(rates), "missing": sorted(set(ids) - set(rates))}


def revalue_missing(db: Session) -> int:
    """Fill in USD values for records that were imported before a rate existed."""
    count = 0
    rows = db.scalars(
        select(RevenueRecord).where(
            RevenueRecord.usd_net_amount.is_(None),
            RevenueRecord.currency != "USD",
            RevenueRecord.superseded_by_id.is_(None),
        )
    )
    for row in rows:
        conv = cfg_service.to_usd(db, row.net_amount, row.currency, row.period_end)
        if conv:
            row.usd_net_amount, row.fx_rate_id = conv
            count += 1
    return count


# ---------------------------------------------------------------- the pass


def ensure_accounts(db: Session, settings: Settings) -> None:
    """Accounts implied by the environment. A key removed later only disables its account."""
    key = settings.clore_api_key.get_secret_value() if settings.clore_api_key else ""
    platform = _platform(db, "clore")
    account = db.scalars(
        select(IntegrationAccount).where(IntegrationAccount.platform_id == platform.id)
    ).first()
    if key and account is None:
        db.add(IntegrationAccount(platform_id=platform.id, label="Clore.ai", config={}))
    elif account is not None and not account.config.get("removed_at"):  # taken off by the owner
        account.is_enabled = bool(key)
        if not key:
            account.status = IntegrationStatus.NOT_CONFIGURED
    platform = _platform(db, "kryptex")
    for pair in (p.strip() for p in settings.kryptex_addresses.split(",") if p.strip()):
        coin, sep, address = pair.partition(":")
        if not sep or not coin or not address:
            continue
        label = f"{coin.upper()} {address[:10]}"
        exists = db.scalar(
            select(IntegrationAccount.id).where(
                IntegrationAccount.platform_id == platform.id, IntegrationAccount.label == label
            )
        )
        if not exists:
            db.add(
                IntegrationAccount(
                    platform_id=platform.id,
                    label=label,
                    config={"coin": coin.lower(), "address": address},
                )
            )
    db.flush()


def _run_account(
    db: Session,
    settings: Settings,
    account: IntegrationAccount,
    code: str,
    http: httpx.Client,
    now: datetime,
    sleep: Any,
    force: bool = False,
) -> SyncRun:
    run = SyncRun(integration_account_id=account.id, job=f"{code}.sync", started_at=now)
    db.add(run)
    db.flush()
    nested = db.begin_nested()
    try:
        if code == "clore":
            client = clore_api.CloreClient(http, settings.clore_api_key.get_secret_value(), sleep)
            counts = sync_clore(db, account, run, client, now)
        else:
            client = kryptex_api.KryptexClient(
                http, account.config["coin"], account.config["address"], sleep
            )
            last_full = account.config.get("full_at")
            full = (
                force
                or not last_full
                or not timedelta(0) < now - datetime.fromisoformat(last_full) < KRYPTEX_FULL_EVERY
            )
            counts = sync_kryptex(db, account, run, client, now, full)
            if full:
                account.config = {**account.config, "full_at": now.isoformat()}
        nested.commit()
    except (
        IntegrationError,
        ArithmeticError,
        LookupError,
        OSError,
        TypeError,
        ValueError,
        SQLAlchemyError,
    ) as exc:
        nested.rollback()  # all or nothing per account: a half-read pass adds no data
        if isinstance(exc, SQLAlchemyError):  # one refused row mustn't stop the others either
            exc = IntegrationError(
                "bad_response", f"{code}: a row couldn't be stored ({getattr(exc, 'orig', exc)})"
            )
        elif not isinstance(exc, IntegrationError):  # nor a reply we can't read
            exc = IntegrationError("bad_response", f"{code}: unreadable reply ({exc})")
        run.status = SyncStatus.FAILED
        run.error = f"{exc.kind}: {exc}"[:1000]
        account.status = IntegrationStatus.ERROR
        account.last_error, account.last_error_at = run.error, now
        if exc.kind == "blocked":  # a site's ban: a rejected key can be fixed and retried at once
            account.config = {
                **account.config,
                "backoff_until": (now + REFUSAL_BACKOFF).isoformat(),
            }
    else:
        run.status = SyncStatus.SUCCESS
        run.records_fetched, run.records_inserted = counts.fetched, counts.inserted
        run.records_updated, run.records_skipped = counts.updated, counts.skipped
        run.details = counts.details
        account.status = IntegrationStatus.OK
        account.last_success_at, account.last_error = now, None
        account.config = {k: v for k, v in account.config.items() if k != "backoff_until"}
    run.finished_at = utcnow()
    db.flush()
    return run


def run_one(
    db: Session,
    settings: Settings,
    account: IntegrationAccount,
    *,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
    sleep: Any = None,
) -> SyncRun:
    """One Kryptex account read now, as the hourly pass would: for an address just added, so its
    figures show at once. The same requests as one account of a pass, no more."""
    import time

    now = now or utcnow()
    with make_client(transport) as http:
        return _run_account(db, settings, account, "kryptex", http, now, sleep or time.sleep, True)


def run_pass(
    db: Session,
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
    sleep: Any = None,
    force: bool = False,
    ctx: AuditContext = SYSTEM_CTX,
) -> dict[str, Any]:
    """One full pass. Commits per step, so a crash later keeps what already succeeded."""
    import time

    from app.services import salad  # imports modules that import this one

    now = now or utcnow()
    sleep = sleep or time.sleep
    ensure_accounts(db, settings)
    db.commit()
    summary: dict[str, Any] = {"accounts": [], "at": now.isoformat()}
    accounts = db.scalars(
        select(IntegrationAccount)
        .where(IntegrationAccount.is_enabled.is_(True))
        .order_by(IntegrationAccount.id)
    ).all()
    codes = dict(db.execute(select(Platform.id, Platform.code)).all())
    with make_client(transport) as http:
        try:
            summary["prices"] = sync_prices(db, http, now)
            db.commit()
        except IntegrationError as exc:
            db.rollback()
            summary["prices"] = {"error": f"{exc.kind}: {exc}"}
        if settings.market_enabled:
            summary["market"] = market.collect(db, http, now, sleep, force)
            db.commit()
            # Salad's public demand list, at most once an hour, on a client of its own; a
            # failure is logged and never stops the pass.
            summary["salad_demand"] = salad.collect_guarded(db, now, transport, sleep)
        for account in accounts:
            code = codes[account.platform_id]
            if code not in SYNCED_PLATFORMS:  # machines on the network have their own timer
                continue
            until = account.config.get("backoff_until")
            if not force and until and datetime.fromisoformat(until) > now:
                summary["accounts"].append({"id": account.id, "status": "backing_off"})
                continue
            run = _run_account(db, settings, account, code, http, now, sleep, force)
            db.commit()
            summary["accounts"].append(
                {"id": account.id, "status": run.status.value, "error": run.error}
            )
        revalued = revalue_missing(db)
        if revalued:
            summary["revalued"] = revalued
        # Coins that left the Clore wallet are sold coins, counted at the moment they left.
        from app.services import wallet_sales  # imports modules that import this one

        sold = wallet_sales.auto_record(db, ctx)
        if sold:
            summary["coins_sold"] = [s.id for s in sold]
        db.commit()
    today = accounting.business_day(db, now)
    project.sync_ownership(db, ctx, today)
    add_monthly_expenses(db, today)
    # Each partner's fixed platform and withdrawal fee for the months that have none yet.
    from app.services import dues  # dues imports modules that import this one

    summary["fees"] = {kind: dues.ensure_fees(db, ctx, kind, today) for kind in ("gpu", "asic")}
    write_local_agent_token(db, settings)
    db.commit()
    # A card split off into its own machine has no days before its card went in.
    from app.services import card_machines  # imports accounting, which imports this module

    if (repaired := card_machines.repair(db, ctx)) is not None:
        summary["card_machines_repaired_from"] = repaired.isoformat()
    from app.services import card_names
    if renamed := card_names.apply(db, ctx):  # one name for each card, on every page
        summary["card_names"] = renamed
    db.commit()
    # Salad's estimates after the owner's last entry; a new entry may have dropped older ones.
    first = today - timedelta(days=RECOMPUTE_DAYS)
    if (estimated := salad.refresh_guarded(db, now)) is not None:
        first = min(first, estimated)
    summary["recompute"] = distribution.recompute_range(db, ctx, first, today, now)
    db.commit()
    summary["alerts"] = alerts.evaluate(db, now)
    db.commit()
    return summary


def add_monthly_expenses(db: Session, today: date) -> int:
    """Repeats bills marked as monthly, such as internet. Voiding the latest one stops the chain."""
    count = 0
    roots = db.scalars(select(Expense).where(Expense.reference.like(MONTHLY_PREFIX + "%")))
    latest: dict[str, Expense] = {}
    for row in roots:
        current = latest.get(row.reference)
        if current is None or row.incurred_on > current.incurred_on:
            latest[row.reference] = row
    for row in latest.values():
        while row.voided_at is None:
            year, month = (row.incurred_on.year, row.incurred_on.month + 1)
            if month > 12:
                year, month = year + 1, 1
            day = min(row.incurred_on.day, monthrange(year, month)[1])
            next_on = date(year, month, day)
            if next_on > today:
                break
            copy = Expense(
                incurred_on=next_on,
                category=row.category,
                description=row.description,
                amount_usd=row.amount_usd,
                allocation=row.allocation,
                device_id=row.device_id,
                asset_id=row.asset_id,
                allocation_detail=row.allocation_detail,
                reference=row.reference,
                created_by=row.created_by,
            )
            db.add(copy)
            db.flush()
            count += 1
            row = copy
    return count


def write_local_agent_token(db: Session, settings: Settings) -> None:
    """The panel runs on the rig itself, so the agent needs no manual setup. This machine is the one
    with the rental server, or the only device there is. If the file and the stored token disagree,
    because the token was renewed on the page or the file was lost, a new one replaces both;
    otherwise the readings would stop for good. A token set by hand in agent.env is left alone."""
    path = settings.local_agent_token_file
    if not path or Path(MANUAL_AGENT_ENV).exists():
        return
    from app.services import salad  # imports modules that import this one

    devices = list(db.scalars(select(Device).where(Device.archived_at.is_(None))))
    rental = set(
        db.scalars(
            select(DevicePlatformLink.device_id).where(
                DevicePlatformLink.role == PlatformRole.RENTAL,
                DevicePlatformLink.device_id.in_([d.id for d in devices] or [-1]),
                salad.not_salad_link(),  # the panel's rig is the Clore server
            )
        )
    )
    if len(rental) == 1:
        local = next(d for d in devices if d.id in rental)
    elif len(devices) == 1:
        local = devices[0]
    else:
        return
    target = Path(path)
    current = target.read_text(encoding="ascii").strip() if target.exists() else ""
    if current and enrolment.hash_secret(current) == local.agent_token_hash:
        return
    token = secrets.token_urlsafe(32)
    target.write_text(token + "\n", encoding="ascii")
    target.chmod(0o600)
    local.agent_token_hash = enrolment.hash_secret(token)


def backfill_links(db: Session, link: DevicePlatformLink) -> int:
    """Attach what was seen before the link existed, from its active_from onward."""
    start = datetime(
        link.active_from.year, link.active_from.month, link.active_from.day, tzinfo=UTC
    )
    count = 0
    for snap in db.scalars(
        select(DeviceStatusSnapshot).where(
            DeviceStatusSnapshot.integration_account_id == link.integration_account_id,
            DeviceStatusSnapshot.external_id == link.external_id,
            DeviceStatusSnapshot.device_id.is_(None),
            DeviceStatusSnapshot.captured_at >= start,
        )
    ):
        snap.device_id = link.device_id
        count += 1
    if link.role is PlatformRole.RENTAL:
        for rental in db.scalars(
            select(Rental).where(
                and_(
                    Rental.integration_account_id == link.integration_account_id,
                    Rental.external_server_id == link.external_id,
                    Rental.device_id.is_(None),
                    Rental.started_at >= start,
                )
            )
        ):
            rental.device_id = link.device_id
            count += 1
    else:
        for rec in db.scalars(
            select(RevenueRecord).where(
                RevenueRecord.integration_account_id == link.integration_account_id,
                RevenueRecord.device_id.is_(None),
                RevenueRecord.period_start >= start,
            )
        ):
            rec.device_id = link.device_id
            count += 1
    return count


def online_devices(db: Session) -> list[Device]:
    return list(db.scalars(select(Device).where(Device.archived_at.is_(None))))


def collection(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Data collection as the settings card shows it (read-only): the last time any reading pass
    finished (a platform account's or the machines'), and whether the timer is running, i.e. a
    pass finished within two of its intervals (a missed tick or two is not "off")."""
    now = now or utcnow()
    last = db.scalar(select(func.max(SyncRun.finished_at)))
    on = last is not None and now - last <= timedelta(minutes=2 * TIMER_MINUTES + 5)
    return {"auto_sync": on, "interval_minutes": TIMER_MINUTES, "last_run_at": last}
