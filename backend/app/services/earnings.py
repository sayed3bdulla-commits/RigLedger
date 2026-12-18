"""What each mining machine earns a day, from three places that don't depend on each other:

- measured: the panel's own books, i.e. what the pool or the wallet really credited, per day;
- the pool: its daily reward chart, as the pool reports it;
- expected: what the machine's own average hashrate should earn at the network's current size,
  block reward and pool fee, all as the pool reports them.

The first is the figure shown; the other two check it. Nothing is filled in: a source that can't
say leaves its figure empty, and a day the machine wasn't watched for is left out, not counted as 0.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.integrations import kryptex as kryptex_api
from app.models import (
    DailyDevicePnl,
    Device,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    IntegrationAccount,
    Platform,
    PlatformSnapshot,
)
from app.models.common import DeviceType, OperatingState, PlatformRole
from app.services import accounting
from app.services import settings as cfg_service

WINDOW_DAYS = 7
FULL_DAY_HOURS = Decimal(22)  # watched for less than this, a day is partial and left out
HASH_WINDOW = timedelta(hours=24)
HASH_MAX_GAP = timedelta(hours=1)  # a longer silence says nothing about the hashrate in it
HASH_MIN_COVER = Decimal(12 * 3600)
POOL_INFO_FRESH = timedelta(days=1)
CENT = Decimal("0.01")
# Each miner on its own (the owner, 2026-12-10: «حسب كم يعطي هاشريت»): a miner the pool last saw
# this long ago, or stopped, adds nothing now; one seen for less than an hour counts its latest.
WORKER_FRESH = timedelta(hours=2)
WORKER_MIN_COVER = Decimal(3600)


def _links(db: Session, device_id: int, today: date) -> list[tuple[IntegrationAccount, str]]:
    """The device's mining accounts today, with their platform's code."""
    return list(
        db.execute(
            select(IntegrationAccount, Platform.code)
            .join(Platform, Platform.id == IntegrationAccount.platform_id)
            .join(
                DevicePlatformLink,
                DevicePlatformLink.integration_account_id == IntegrationAccount.id,
            )
            .where(
                DevicePlatformLink.device_id == device_id,
                DevicePlatformLink.role == PlatformRole.MINING,
                DevicePlatformLink.active_from <= today,
                or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
            )
        )
        .all()
    )


def mining_devices(db: Session, today: date) -> list[Device]:
    ids = db.scalars(
        select(DevicePlatformLink.device_id).where(
            DevicePlatformLink.role == PlatformRole.MINING,
            DevicePlatformLink.active_from <= today,
            or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
        )
    ).all()
    return list(
        db.scalars(
            select(Device)
            .where(Device.id.in_(set(ids)), Device.archived_at.is_(None))
            .order_by(Device.id)
        )
    )


def _latest(db: Session, account_id: int, endpoint: str) -> PlatformSnapshot | None:
    return db.scalars(
        select(PlatformSnapshot)
        .where(
            PlatformSnapshot.integration_account_id == account_id,
            PlatformSnapshot.endpoint == endpoint,
        )
        .order_by(PlatformSnapshot.captured_at.desc())
        .limit(1)
    ).first()


def _usd(db: Session, amount: Decimal, coin: str, now: datetime) -> Decimal | None:
    conv = cfg_service.to_usd(db, amount, coin, now)
    return conv[0] if conv else None


def history(db: Session, device_id: int, today: date) -> list[dict[str, Any]]:
    """The last days' mining, today last and still running: its coins at their worth now
    (services/coin_value.py), as the reports show it."""
    rows = {
        r.day: r
        for r in db.scalars(
            select(DailyDevicePnl).where(
                DailyDevicePnl.device_id == device_id,
                DailyDevicePnl.day >= today - timedelta(days=WINDOW_DAYS),
                DailyDevicePnl.day <= today,
            )
        )
    }
    out = []
    for back in range(WINDOW_DAYS, -1, -1):
        day = today - timedelta(days=back)
        row = rows.get(day)
        out.append(
            {
                "day": day,
                "usd": row.mining_value + row.mining_revenue_unconfirmed if row else None,
                "unconfirmed": row.mining_revenue_unconfirmed if row else None,
                # The part once estimated from a hashrate (before round 5; kept as booked).
                "estimate": row.mining_estimate_hashrate if row else None,
                # Rented hours aren't mining days: only mining and downtime count as watched. A
                # day with an estimate in it isn't a measured day.
                "full": bool(row and day < today and not row.mining_estimate_hashrate
                             and row.mining_hours + row.downtime_hours >= FULL_DAY_HOURS),
            }
        )
    return out


def _measured(days: list[dict[str, Any]]) -> dict[str, Any] | None:
    full = [d["usd"] for d in days if d["full"]]
    if not full:
        return None
    return {"usd": (sum(full, ZERO) / len(full)).quantize(CENT), "days": len(full)}


def _pool(db: Session, account: IntegrationAccount, now: datetime) -> dict[str, Any] | None:
    """The pool's own daily reward, for finished UTC days. The first day with a reward is when
    mining there began, part of a day, so it is left out."""
    snap = _latest(db, account.id, "reward-chart")
    coin = str(account.config.get("coin") or "").upper()
    if snap is None or not isinstance(snap.payload, list) or not coin:
        return None
    points = sorted(
        (day, amount)
        for p in snap.payload
        if isinstance(p, dict)
        and (day := kryptex_api.reward_day(p)) is not None
        and (amount := kryptex_api.to_decimal(p.get("reward"))) is not None
        and day < now.astimezone(UTC).date()
    )
    started = next((i for i, (_d, amount) in enumerate(points) if amount > 0), None)
    if started is None:
        return None
    finished = points[started + 1:][-WINDOW_DAYS:]
    if not finished:
        return None
    per_day = sum((a for _d, a in finished), ZERO) / len(finished)
    usd = _usd(db, per_day, coin, now)
    if usd is None:
        return None
    return {"usd": usd.quantize(CENT), "days": len(finished), "coin": per_day, "currency": coin}


def average_hashrate(db: Session, device_id: int, now: datetime) -> dict[str, Any] | None:
    """Over the last day, weighted by time, a stop counting as nothing. The machine's own readings
    beat the pool's when both exist: they come every minute and aren't share luck."""
    streams: dict[int, list[DeviceStatusSnapshot]] = defaultdict(list)
    for snap in db.scalars(
        select(DeviceStatusSnapshot)
        .where(
            DeviceStatusSnapshot.device_id == device_id,
            DeviceStatusSnapshot.captured_at >= now - HASH_WINDOW,
            DeviceStatusSnapshot.captured_at <= now,
            DeviceStatusSnapshot.hashrate_unit.is_not(None),
        )
        .order_by(DeviceStatusSnapshot.captured_at)
    ):
        streams[snap.integration_account_id].append(snap)
    codes = dict(
        db.execute(
            select(IntegrationAccount.id, Platform.code)
            .join(Platform, Platform.id == IntegrationAccount.platform_id)
            .where(IntegrationAccount.id.in_(list(streams)))
        )
        .all()
    )
    best = None
    for account_id, snaps in streams.items():
        covered, hashes = ZERO, ZERO
        for snap, following in zip(snaps, snaps[1:], strict=False):
            gap = Decimal(str(min(following.captured_at - snap.captured_at, HASH_MAX_GAP)
                              .total_seconds()))
            running = snap.state is OperatingState.RUNNING and snap.hashrate
            covered += gap
            hashes += (snap.hashrate if running else ZERO) * gap
        if covered < HASH_MIN_COVER:
            continue
        source = "machine" if codes.get(account_id) == "lan" else "pool"
        rank = (source == "machine", covered)
        if best is None or rank > best[0]:
            best = (rank, {"hs": hashes / covered, "source": source,
                           "hours": (covered / 3600).quantize(CENT)})
    return best[1] if best else None


def _expected(
    db: Session, account: IntegrationAccount, hashrate: Decimal, now: datetime
) -> dict[str, Any] | None:
    """The machine's share of the network times the coin the network pays a day, less the pool's
    fee: hashrate / network hashrate * blocks a day * block reward * (1 - fee)."""
    snap = _latest(db, account.id, "pool-info")
    coin = str(account.config.get("coin") or "").upper()
    if snap is None or not isinstance(snap.payload, dict):
        return None
    if now - snap.captured_at > POOL_INFO_FRESH:
        return None
    info = snap.payload
    net, block_time, reward, fee = (
        kryptex_api.to_decimal(info.get(k)) for k in ("net_hashrate", "block_time", "block_reward",
                                                      "fee")
    )
    if not (net and net > 0 and block_time and block_time > 0 and reward and reward > 0
            and fee is not None and 0 <= fee < 1):
        return None
    per_day = hashrate / net * (Decimal(86400) / block_time) * reward * (1 - fee)
    usd = _usd(db, per_day, coin, now)
    if usd is None:
        return None
    return {"usd": usd.quantize(CENT), "coin": per_day, "currency": coin,
            "network_hashrate": net, "block_reward": reward, "fee": fee}


def _worker_speed(db: Session, device_id: int, account_id: int, worker: str, now: datetime
                  ) -> tuple[Decimal, Decimal] | None:
    """(hashrate, hours watched) of one miner of the device over the last day, a stop counting as
    nothing; (0, hours) when the pool hasn't seen it lately or it stopped; None if never seen."""
    snaps = list(db.scalars(
        select(DeviceStatusSnapshot)
        .where(
            DeviceStatusSnapshot.device_id == device_id,
            DeviceStatusSnapshot.integration_account_id == account_id,
            DeviceStatusSnapshot.external_id == worker,
            DeviceStatusSnapshot.captured_at >= now - HASH_WINDOW,
            DeviceStatusSnapshot.captured_at <= now,
            DeviceStatusSnapshot.hashrate_unit.is_not(None),
        )
        .order_by(DeviceStatusSnapshot.captured_at)
    ))
    if not snaps:
        return None
    covered, hashes = ZERO, ZERO
    for snap, following in zip(snaps, snaps[1:], strict=False):
        gap = Decimal(str(min(following.captured_at - snap.captured_at, HASH_MAX_GAP)
                          .total_seconds()))
        running = snap.state is OperatingState.RUNNING and snap.hashrate
        covered += gap
        hashes += (snap.hashrate if running else ZERO) * gap
    hours = (covered / 3600).quantize(CENT)
    last = snaps[-1]
    if (now - last.captured_at > WORKER_FRESH or last.state is not OperatingState.RUNNING
            or not last.hashrate):
        return ZERO, hours
    if covered < WORKER_MIN_COVER:
        return last.hashrate, hours
    return hashes / covered, hours


def workers_expected(db: Session, device_id: int, today: date, now: datetime
                     ) -> dict[str, Any] | None:
    """The device's pool miners today, each valued at its own hashrate (`_expected`), added up;
    None when no miner of it has been seen with a pool that says what the network pays."""
    links = db.execute(
        select(IntegrationAccount, DevicePlatformLink.external_id)
        .join(Platform, Platform.id == IntegrationAccount.platform_id)
        .join(DevicePlatformLink,
              DevicePlatformLink.integration_account_id == IntegrationAccount.id)
        .where(
            Platform.code == "kryptex",
            DevicePlatformLink.device_id == device_id,
            DevicePlatformLink.role == PlatformRole.MINING,
            DevicePlatformLink.external_id.is_not(None),
            DevicePlatformLink.active_from <= today,
            or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
        )
        .order_by(DevicePlatformLink.id)
    ).all()
    found, workers, seen = None, [], set()
    usd = coin = hs = hours = ZERO
    for account, worker in links:
        if (account.id, worker) in seen:
            continue
        seen.add((account.id, worker))
        speed = _worker_speed(db, device_id, account.id, worker, now)
        if speed is None:
            continue
        rate, watched = speed
        value = _expected(db, account, rate, now) if rate > 0 else None
        if rate > 0 and value is None:
            continue  # no word from the pool on what the network pays
        workers.append({"worker": worker, "account_id": account.id, "hashrate": rate,
                        "usd": value["usd"] if value else ZERO.quantize(CENT)})
        if value is not None:
            if found is not None and value["currency"] != found["currency"]:
                coin = None  # miners on different coins: only the dollars add up
            elif coin is not None:
                coin += value["coin"]
            found = found or value
            usd += value["usd"]
        hs += rate
        hours = max(hours, watched)
    if found is None:
        return None
    return {**found, "usd": usd.quantize(CENT), "coin": coin, "hashrate": hs, "hours": hours,
            "workers": workers}


def _owner(db: Session, device_id: int, today: date) -> Decimal | None:
    rate = cfg_service.device_rate_on(db, device_id, today)
    if rate is None or rate.mining_estimate_usd_per_hour is None:
        return None
    return (rate.mining_estimate_usd_per_hour * 24).quantize(CENT)


def _gap(figure: dict[str, Any] | None, base: Decimal | None) -> Decimal | None:
    """How far a check is from the measured figure, in percent of it."""
    if figure is None or not base:
        return None
    return ((figure["usd"] - base) / base * 100).quantize(Decimal("0.1"))


def month_mining(db: Session, device_id: int, today: date) -> tuple[Decimal, Decimal]:
    """(this month's mining, the part of it the pool hasn't confirmed yet): the machines table's
    `month_usd` and `month_unconfirmed_usd` (services/machines.py), from the same rows."""
    rows = db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id == device_id, DailyDevicePnl.day >= today.replace(day=1))).all()
    waiting = sum((r.mining_revenue_unconfirmed for r in rows), ZERO)
    return sum((r.mining_value for r in rows), ZERO) + waiting, waiting


def month_estimated(db: Session, device_id: int, today: date) -> Decimal:
    """The part of this month's unconfirmed mining that was estimated from a hashrate (only days
    booked before round 5 have one): never confirmed by a pool, so labelled on its own."""
    return sum((r.mining_estimate_hashrate for r in db.scalars(select(DailyDevicePnl).where(
        DailyDevicePnl.device_id == device_id, DailyDevicePnl.day >= today.replace(day=1),
        DailyDevicePnl.day <= today))), ZERO)


def device_earnings(db: Session, device: Device, now: datetime) -> dict[str, Any]:
    today = accounting.business_today(db)
    days = history(db, device.id, today)
    measured = _measured(days)
    pool_account = next(
        (a for a, code in _links(db, device.id, today) if code == "kryptex"
         # A wallet shared by several machines can't say which one earned what.
         and _single_device(db, a.id, today)),
        None,
    )
    pool = _pool(db, pool_account, now) if pool_account else None
    speed = average_hashrate(db, device.id, now)
    # What each of its miners earns at the hashrate the pool sees from it, added up: a machine
    # with two miners (or one that started today) counts every one of them.
    # A machine's own readings (an ASIC on the network) still come first.
    expected = (None if speed and speed["source"] == "machine"
                else workers_expected(db, device.id, today, now))
    if expected is not None:
        speed = {"hs": expected["hashrate"], "source": "pool", "hours": expected["hours"]}
    elif pool_account and speed:
        expected = _expected(db, pool_account, speed["hs"], now)
    owner = _owner(db, device.id, today)
    # Nothing is worked out from a typed or learned hashrate (round 5): without a measured figure,
    # the pool's rate for the hashrate it sees or the owner's own figure, there is none.
    per_day, basis = None, None
    if measured:
        per_day, basis = measured["usd"], "measured"
    elif expected:
        per_day, basis = expected["usd"], "expected"
    elif owner is not None:
        per_day, basis = owner, "owner"
    base = measured["usd"] if measured else None
    month = month_mining(db, device.id, today)
    return {
        "device_id": device.id,
        "name": device.name,
        "side": "asic" if device.device_type is DeviceType.ASIC else "gpu",
        "per_day": per_day,
        "basis": basis,
        "today": days[-1]["usd"],
        "days": days,
        "measured": measured,
        "pool": pool,
        "expected": expected,
        "hashrate": speed,
        "owner_estimate": owner,
        "estimate": None,
        "pool_gap_percent": _gap(pool, base),
        "expected_gap_percent": _gap(expected, base),
        "month_usd": month[0],
        "month_unconfirmed_usd": month[1],
        "month_estimated_usd": month_estimated(db, device.id, today),
    }


def _single_device(db: Session, account_id: int, today: date) -> bool:
    devices = set(
        db.scalars(
            select(DevicePlatformLink.device_id).where(
                DevicePlatformLink.integration_account_id == account_id,
                DevicePlatformLink.role == PlatformRole.MINING,
                DevicePlatformLink.active_from <= today,
                or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
            )
        )
    )
    return len(devices) == 1


def summary(db: Session, now: datetime) -> list[dict[str, Any]]:
    """Every machine that mines, now or later: a new one appears once it's linked to a pool."""
    out = []
    for device in mining_devices(db, accounting.business_today(db)):
        row = device_earnings(db, device, now)
        # A rented card idles its miner by design: no mining row unless it has really mined.
        mined = any(d["usd"] for d in row["days"]) or row["hashrate"] is not None
        if row["side"] == "gpu" and not mined:
            continue
        out.append(row)
    return out
