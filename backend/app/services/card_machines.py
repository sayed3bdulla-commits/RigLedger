"""Cards split off into machines of their own (the owner, 2026-12-09).

A computer with two cards (the rig's 3090 and 4080) is one machine to Clore and to its agent, but
the owner runs each card on its own: its own miner and pool address, its own partners. So a card
can be split off into a machine of its own ("1x NVIDIA GeForce RTX 4080"), which keeps the computer
it sits in as its host (`Device.host_device_id`). From then on:

- the host's agent still reports every card; each reading goes to the machine that holds the card
  (by the card's own UUID), so each machine has its own temperature, power and electricity;
- each machine has its own mining worker linked to it (rig3090, rig4080), so its mining is its own;
- a rental of the whole computer (Clore rents the server, both cards) is shared between the host
  and the machines split off it by `Device.rental_weight`, set from each card's market price when
  it is split (`rental_share`); a machine with no weight counts as one share per card;
- the computer's own draw besides the cards (system overhead) is counted once, on the host.

A machine split off has no agent and no Clore server of its own: they are its host's.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.money import ZERO
from app.core.timeutil import utcnow
from app.models import Device, DeviceGpu, DeviceRate, GpuModel, TelemetryReading
from app.models.common import DeviceType
from app.services import accounting, audit, cards
from app.services import devices as device_service
from app.services.audit import AuditContext

FROM_THE_START = date(2000, 1, 1)
RATE_COPIED = ("rental_fee_percent", "mining_fee_percent", "mining_recognition",
               "revenue_net_of_electricity", "power_w_rental", "power_w_mining")


class SplitError(ValueError):
    pass


def host_of(db: Session, device: Device) -> Device:
    """The computer a machine sits in: its host, or itself."""
    if device.host_device_id is None:
        return device
    return db.get(Device, device.host_device_id) or device


def members(db: Session, host: Device) -> list[Device]:
    """The host and the machines split off it, still in use, host first."""
    split = list(db.scalars(select(Device).where(
        Device.host_device_id == host.id, Device.archived_at.is_(None)).order_by(Device.id)))
    return [host, *split]


def _cards_on(db: Session, device: Device, day: date) -> list[DeviceGpu]:
    return [c for c in db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == device.id))
            if (c.installed_on is None or c.installed_on <= day)
            and (c.removed_on is None or c.removed_on > day)]


def rental_share(db: Session, device: Device, day: date) -> Decimal:
    """This machine's part of a rental of its whole computer on `day`: 1 for a computer nobody
    split; else its weight over the weights of all of the computer's machines."""
    host = host_of(db, device)
    group = members(db, host)
    if len(group) == 1:
        return Decimal(1)

    def weight(d: Device) -> Decimal:
        # A machine with no card that day (a card split off later, 2026-12-10: it was given part
        # of every past day's rental) takes no part of it.
        held = len(_cards_on(db, d, day))
        if not held:
            return ZERO
        if d.rental_weight is not None and d.rental_weight > 0:
            return d.rental_weight
        return Decimal(held)

    weights = {d.id: weight(d) for d in group}
    total = sum(weights.values(), ZERO)
    if total <= 0:  # no card on record that day anywhere in the computer: the host keeps it
        return Decimal(1) if device.id == host.id else ZERO
    return weights.get(device.id, ZERO) / total


def card_price(db: Session, model: GpuModel | None) -> Decimal | None:
    """An hour of this card on the rental market now: the middle of the platforms' fair prices
    (services/market.py), or None when the market has no reading for it."""
    if model is None:
        return None
    from app.services import market  # market imports project, which imports this package

    for card in market.rental(db, utcnow())["cards"]:
        if card["name"].casefold() == model.model_name.casefold():
            return Decimal(card["typical"])
    return None


def route(db: Session, host: Device, readings: list[Any]) -> dict[int, list[Any]]:
    """{machine id: the readings of its cards} for one upload of the host's agent: a reading goes
    to the machine split off the host that holds the card with its UUID, else to the host."""
    owner: dict[str, int] = {}
    for d in members(db, host)[1:]:
        for c in db.scalars(select(DeviceGpu).where(
                DeviceGpu.device_id == d.id, DeviceGpu.removed_on.is_(None),
                DeviceGpu.uuid.is_not(None))):
            owner[c.uuid] = d.id
    out: dict[int, list[Any]] = {host.id: []}
    for r in readings:
        out.setdefault(owner.get(getattr(r, "uuid", None) or "", host.id), []).append(r)
    return out


def split_card(db: Session, ctx: AuditContext, card: DeviceGpu, today: date | None = None
               ) -> Device:
    """Make `card` a machine of its own, from the day it went into the computer. Its readings,
    its project and its part of the computer's rentals follow it; the host keeps the rest."""
    if card.removed_on is not None:
        raise SplitError("that card is no longer in the machine")
    host = db.get(Device, card.device_id)
    if host is None or host.device_type is not DeviceType.GPU_RIG:
        raise SplitError("only a graphics card can be split off")
    if host.host_device_id is not None:
        host = host_of(db, host)
    today = today or accounting.business_today(db)
    others = [c for c in _cards_on(db, db.get(Device, card.device_id), today) if c.id != card.id]
    if not others:
        raise SplitError("the machine has only this card: it is already on its own")
    if card.uuid is None:
        raise SplitError("the card has no identity from the driver yet: wait for its agent")
    model = db.get(GpuModel, card.gpu_model_id) if card.gpu_model_id else None
    label = cards.card_label(model) if model else f"GPU #{card.slot}"
    names = set(db.scalars(select(Device.name)))
    name, copy = f"1x {label}", 1
    while name in names:
        copy += 1
        name = f"1x {label} ({copy})"
    since = card.installed_on or today

    machine = device_service.create_device(
        db, ctx, name=name, device_type=DeviceType.GPU_RIG,
        other_components_cost_usd=ZERO, assembly_cost_usd=ZERO, shipping_customs_cost_usd=ZERO,
        # It exists from the day its card went in: no books, rentals or bills before that.
        commissioned_on=since,
        notes=f"Split off {host.name} (card in slot {card.slot}); reported by its agent.")
    machine.host_device_id = host.id
    rate = db.scalars(select(DeviceRate).where(DeviceRate.device_id == host.id)
                      .order_by(DeviceRate.effective_from.desc())).first()
    device_service.add_rate(db, ctx, machine, effective_from=FROM_THE_START, **(
        {k: getattr(rate, k) for k in RATE_COPIED if getattr(rate, k, None) is not None}
        if rate else {"rental_fee_percent": Decimal(10)}))

    # Its miner, if it was linked to the computer: named after this card ("rig4080").
    _move_miners(db, ctx, card, machine, since)
    # The card moves: out of the host from the day it came, into its own machine from that day.
    cards._close(db, ctx, card, f"split off into {name}", since)  # noqa: SLF001
    moved = DeviceGpu(device_id=machine.id, gpu_model_id=card.gpu_model_id, slot=card.slot,
                      uuid=card.uuid, pci_bus_id=card.pci_bus_id, installed_on=since,
                      purchase_price_usd=card.purchase_price_usd, serial_number=card.serial_number,
                      last_seen_at=card.last_seen_at,
                      notes=f"Split off {host.name}. {card.notes or ''}".strip())
    db.add(moved)
    db.flush()
    audit.record(db, ctx, "create", "device_gpu", moved.id, None, audit.snapshot(moved))
    # Its readings since then are its own: the agent reported it at its slot.
    db.execute(update(TelemetryReading).where(
        TelemetryReading.device_id == card.device_id, TelemetryReading.gpu_index == card.slot,
        TelemetryReading.measured_at >= _day_start(db, since)).values(device_id=machine.id))

    # Shares of a whole-computer rental, by each card's market price (one share where unknown).
    price = card_price(db, model)
    rest = [card_price(db, db.get(GpuModel, c.gpu_model_id) if c.gpu_model_id else None)
            for c in others]
    if price is not None and all(p is not None for p in rest):
        machine.rental_weight = price
        if host.rental_weight is None or host.id == card.device_id:
            host.rental_weight = sum(rest, ZERO)
    db.flush()
    audit.record(db, ctx, "split_card", "device", machine.id, None, {
        "host": host.id, "card": card.id, "from": since.isoformat(),
        "rental_weight": str(machine.rental_weight), "host_weight": str(host.rental_weight)})
    cards.rename(db, ctx, db.get(Device, card.device_id), utcnow())
    return machine


def _day_start(db: Session, day: date) -> datetime:
    return accounting.make_day_context(db, day).start


def model_token(model_name: str) -> str:
    """"RTX 3060 Ti" -> "3060ti": how a worker is named after its card ("rig3060ti")."""
    token = model_name.casefold().replace(" ", "")
    for prefix in ("rtx", "gtx", "geforce"):
        token = token.removeprefix(prefix)
    return token


def worker_card_model(db: Session, worker: str, device: Device, day: date) -> GpuModel | None:
    """The model of the card in `device` a worker is named after: the longest model token in its
    name among the device's cards ("rig3060ti" is a 3060 Ti, not a 3060), when only one card of
    the device has it."""
    name = worker.casefold().replace(" ", "")
    found: dict[str, list[DeviceGpu]] = {}
    for c in _cards_on(db, device, day):
        model = db.get(GpuModel, c.gpu_model_id) if c.gpu_model_id else None
        if model is not None and (token := model_token(model.model_name)) and token in name:
            found.setdefault(token, []).append(c)
    if not found:
        return None
    best = max(found, key=len)
    return db.get(GpuModel, found[best][0].gpu_model_id) if len(found[best]) == 1 else None


def device_for_worker(db: Session, worker: str, day: date) -> Device | None:
    """The one machine in use whose cards include the card a worker is named after (rig4080 ->
    the machine with the 4080), or None when no machine, or several, fit."""
    fits = [d for d in db.scalars(select(Device).where(
        Device.archived_at.is_(None), Device.device_type == DeviceType.GPU_RIG))
        if worker_card_model(db, worker, d, day) is not None]
    return fits[0] if len(fits) == 1 else None


def _move_miners(db: Session, ctx: AuditContext, card: DeviceGpu, machine: Device, since: date
                 ) -> None:
    """The computer's mining workers named after this card go with it, with what they earned and
    reported since `since`."""
    from app.models import DevicePlatformLink, DeviceStatusSnapshot, RevenueRecord
    from app.models.common import PlatformRole

    computer = db.get(Device, card.device_id)
    start = _day_start(db, since)
    links = list(db.scalars(select(DevicePlatformLink).where(
        DevicePlatformLink.device_id == computer.id,
        DevicePlatformLink.role == PlatformRole.MINING,
        (DevicePlatformLink.active_to.is_(None)) | (DevicePlatformLink.active_to >= since))))
    for link in links:
        model = worker_card_model(db, link.external_id, computer, since)
        if model is None or model.id != card.gpu_model_id:
            continue
        if link.active_from >= since:
            link.device_id = machine.id
            moved = link
        else:
            link.active_to = since - timedelta(days=1)
            moved = DevicePlatformLink(device_id=machine.id,
                                       integration_account_id=link.integration_account_id,
                                       role=PlatformRole.MINING, external_id=link.external_id,
                                       active_from=since)
            db.add(moved)
        db.flush()
        db.execute(update(RevenueRecord).where(
            RevenueRecord.integration_account_id == link.integration_account_id,
            RevenueRecord.device_id == computer.id,
            RevenueRecord.period_start >= start).values(device_id=machine.id))
        db.execute(update(DeviceStatusSnapshot).where(
            DeviceStatusSnapshot.integration_account_id == link.integration_account_id,
            DeviceStatusSnapshot.external_id == link.external_id,
            DeviceStatusSnapshot.device_id == computer.id,
            DeviceStatusSnapshot.captured_at >= start).values(device_id=machine.id))
        audit.record(db, ctx, "update", "device_platform_link", moved.id,
                     {"device_id": computer.id}, {"device_id": machine.id,
                                                  "worker": link.external_id})


def split_extras(db: Session, ctx: AuditContext, computer: Device,
                 today: date | None = None) -> list[Device]:
    """The owner's rule (2026-12-10): cards are never merged into one machine. A graphics
    computer that reports more than one card keeps the first (lowest slot) and every other card
    becomes a machine of its own at once, its miner, readings and earnings with it. A card with
    no identity from the driver yet waits for its next reading."""
    if computer.device_type is not DeviceType.GPU_RIG or computer.host_device_id is not None:
        return []
    today = today or accounting.business_today(db)
    held = sorted((c for c in _cards_on(db, computer, today) if c.removed_on is None),
                  key=lambda c: (c.slot if c.slot is not None else 99, c.id))
    made = []
    for card in held[1:]:
        if card.uuid:
            made.append(split_card(db, ctx, card, today))
    return made


def repair(db: Session, ctx: AuditContext) -> date | None:
    """Machines split off before 2026-12-10 were given days from before their card went in (a part
    of the computer's old rentals, and their host lost it). Each starts on its first card's day;
    its days before go, and the books are worked out again from the first wrong day. Returns that
    day, or None when nothing was wrong. Safe to run at every sync."""
    from app.models import DailyDevicePnl
    from app.services import distribution  # imports accounting, which imports this module

    wrong: date | None = None
    for machine in db.scalars(select(Device).where(Device.host_device_id.is_not(None))):
        first = min((c.installed_on for c in db.scalars(select(DeviceGpu).where(
            DeviceGpu.device_id == machine.id)) if c.installed_on), default=None)
        if first is None:
            continue
        if machine.commissioned_on is None or machine.commissioned_on < first:
            machine.commissioned_on = first
        early = list(db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == machine.id, DailyDevicePnl.day < first)))
        shared = [r.day for r in db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == machine.host_device_id, DailyDevicePnl.day < first))
            if "rental_share" in (r.inputs or {})]
        days = [r.day for r in early] + shared
        for r in early:
            db.delete(r)
        if days:
            wrong = min([*days, *([wrong] if wrong else [])])
    db.flush()
    if wrong is not None:
        audit.record(db, ctx, "repair", "card_machines", None, None, {"from": wrong.isoformat()})
        distribution.refresh_from(db, ctx, wrong)
    return wrong
