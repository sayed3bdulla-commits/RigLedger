"""The cards in a machine, kept true by what its own agent sees every minute.

The agent sends each card's UUID from the driver. That identity stays with the card whichever slot
or machine it is in; nvidia-smi's index is only its place in the PCI order and shifts when a card
is added or taken out, so the index never tells cards apart when a UUID is there.

- A card the panel has not seen is added, its model recognised from the driver's name and the
  memory it reports (a 22 GB 2080 Ti is not the catalogue's 11 GB one: it gets its own model).
- A card the panel knew only by hand (no UUID yet) is matched to the first reading of its model.
- A card that moved from another machine, or came back after being taken out, gets a new row
  from that day, so each machine's past days keep the cards they really had. Its project follows.
- A card swapped for a new one in the same slot is taken out of the books from the day the new
  one appeared (2026-12-07). Any other card the machine has stopped reporting for a whole day is
  taken out from the day after it was last seen. A card that drops out for a few minutes, or a
  machine that is switched off, changes nothing: only the machine's own readings can show a card
  is gone.

Projects are then given to new cards by project.sync_ownership.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Asset, Device, DeviceGpu, GpuModel, Project
from app.models.common import DeviceType
from app.services import accounting, audit, card_names
from app.services.audit import AuditContext

MISSING_AFTER = timedelta(hours=24)
RENAME_AFTER = timedelta(hours=1)
AUTO_NAME = re.compile(r"^\d+x \S")
NAME_NOISE = ("NVIDIA ", "GeForce ")


@dataclass(frozen=True)
class SeenCard:
    index: int
    name: str | None = None
    uuid: str | None = None
    bus_id: str | None = None
    memory_total_mb: int | None = None
    subsystem: str | None = None  # nvidia-smi's pci.sub_device_id: who made the card


def memory_gb(memory_mb: int | None) -> int | None:
    """nvidia-smi gives MiB: a 24 GB card shows 24576, a 12 GB card 12288."""
    return round(memory_mb / 1024) if memory_mb else None


def recognise(db: Session, name: str | None, memory_mb: int | None) -> GpuModel | None:
    """The catalogue model whose name is in the driver's name (the longest such name, so
    "RTX 3060 Ti" wins over "RTX 3060"), with the memory the card reports. A card the catalogue has
    under another memory size, or not at all, is added as its own model."""
    if not name:
        return None
    gb = memory_gb(memory_mb)
    catalog = list(db.scalars(select(GpuModel)))
    named = [m for m in catalog if m.model_name.casefold() in name.casefold()]
    if named:
        longest = max(len(m.model_name) for m in named)
        named = [m for m in named if len(m.model_name) == longest]
        if gb is None:
            return named[0]
        same = next((m for m in named if m.vram_gb == gb), None)
        if same is not None:
            return same
        base = named[0]
        model = GpuModel(
            manufacturer=base.manufacturer, series=base.series, model_name=base.model_name,
            architecture=base.architecture, vram_gb=gb, memory_type=base.memory_type,
            reference_power_w=base.reference_power_w, release_year=base.release_year,
            spec_source="Reported by the card's driver",
            notes=f"Found by the agent with {gb} GB; the catalogue's {base.model_name} has "
                  f"{base.vram_gb} GB.",
        )
    else:
        if gb is None:
            return None
        short = name
        for noise in NAME_NOISE:
            short = short.replace(noise, "")
        short = short.strip()[:64] or name[:64]
        existing = next((m for m in catalog if m.model_name.casefold() == short.casefold()
                         and m.vram_gb == gb), None)
        if existing is not None:
            return existing
        model = GpuModel(
            manufacturer="NVIDIA" if "nvidia" in name.casefold() else name.split()[0][:32],
            model_name=short, vram_gb=gb, spec_source="Reported by the card's driver",
            notes="Not in the catalogue: added when the agent first found it.",
        )
    db.add(model)
    db.flush()
    return model


def _close(db: Session, ctx: AuditContext, card: DeviceGpu, why: str,
           day: date | None = None) -> None:
    """Out of the books from `day`, else from the day after it was last seen."""
    seen = card.last_seen_at
    if day is None:
        day = (accounting.business_day(db, seen) + timedelta(days=1) if seen
               else accounting.business_today(db))
    if card.installed_on and day < card.installed_on:
        day = card.installed_on
    before = {"removed_on": None}
    card.removed_on = day
    audit.record(db, ctx, "update", "device_gpu", card.id, before,
                 {"removed_on": day.isoformat(), "why": why})


def _match_by_hand(active: list[DeviceGpu], taken: set[int], seen: SeenCard,
                   model: GpuModel | None) -> DeviceGpu | None:
    """A card entered by hand, or seen before the agent sent UUIDs: same model, preferring the
    same slot. A reading whose model is unknown takes a card in its own slot only."""
    free = [c for c in active if c.uuid is None and c.id not in taken]
    if model is not None:
        same = [c for c in free if c.gpu_model_id == model.id]
        for c in same:
            if c.slot == seen.index:
                return c
        if same:
            return min(same, key=lambda c: (c.slot is not None, c.id))
    return next((c for c in free if c.slot == seen.index
                 and (c.gpu_model_id is None or model is None)), None)


def detect(db: Session, ctx: AuditContext, device: Device, seen_cards: list[SeenCard],
           now: datetime) -> bool:
    """Bring the device's cards in line with one reading. True when the inventory changed."""
    active = list(db.scalars(select(DeviceGpu).where(
        DeviceGpu.device_id == device.id, DeviceGpu.removed_on.is_(None)
    ).order_by(DeviceGpu.id)))
    today = accounting.business_day(db, now)  # the reading's day, not the clock's
    # A card whose project the owner archived or deleted (sold, thrown away, broken) and that
    # this machine still reports is not brought back: restoring the project does that.
    archived = set(db.scalars(
        select(DeviceGpu.uuid).join(Asset, Asset.device_gpu_id == DeviceGpu.id)
        .join(Project, Project.id == Asset.project_id)
        .where(Project.archived_at.is_not(None), Project.keeps_books.is_(True),
               DeviceGpu.uuid.is_not(None)))) - {c.uuid for c in active}
    changed = False
    taken: set[int] = set()
    new: set[int] = set()  # cards first found in this reading
    for seen in seen_cards:
        if seen.uuid and seen.uuid in archived:
            continue
        model = recognise(db, seen.name, seen.memory_total_mb)
        card: DeviceGpu | None = None
        if seen.uuid:
            card = next((c for c in active if c.uuid == seen.uuid), None)
            if card is None:
                elsewhere = db.scalars(select(DeviceGpu).where(
                    DeviceGpu.uuid == seen.uuid, DeviceGpu.removed_on.is_(None))).first()
                if elsewhere is not None:  # moved here: it counts here from today
                    _close(db, ctx, elsewhere, f"moved to {device.name}", today)
                    db.flush()
                    changed = True
                card = _match_by_hand(active, taken, seen, model)
        else:  # an agent that sends no UUID: the slot is all there is to go by
            card = next((c for c in active if c.slot == seen.index and c.id not in taken), None)
        if card is None:
            card = DeviceGpu(
                device_id=device.id, gpu_model_id=model.id if model else None, slot=seen.index,
                uuid=seen.uuid, installed_on=today, purchase_price_usd=Decimal(0),
                notes="Found by the machine's agent; purchase cost not entered yet.",
            )
            db.add(card)
            db.flush()
            active.append(card)
            new.add(card.id)
            audit.record(db, ctx, "create", "device_gpu", card.id, None, audit.snapshot(card))
            changed = True
        else:
            before = {"slot": card.slot, "uuid": card.uuid, "gpu_model_id": card.gpu_model_id}
            card.slot = seen.index
            card.uuid = card.uuid or seen.uuid
            if card.gpu_model_id is None and model is not None:
                card.gpu_model_id = model.id
            after = {"slot": card.slot, "uuid": card.uuid, "gpu_model_id": card.gpu_model_id}
            if after != before:
                audit.record(db, ctx, "update", "device_gpu_detection", card.id, before, after)
                changed = changed or before["gpu_model_id"] != after["gpu_model_id"]
        card.pci_bus_id = seen.bus_id or card.pci_bus_id
        card.last_seen_at = now
        maker = card_names.brand_from_subsystem(seen.subsystem)
        if maker and not card.brand:  # read from the card; what the owner typed stays
            card.brand = maker
            if maker == "NVIDIA" and not card.edition:
                card.edition = card_names.FOUNDERS
            changed = True
        taken.add(card.id)
    if seen_cards:  # a reading with no cards at all says the driver is down, not that they left
        replaced = (_replaced(active, taken, new, today) if any(s.uuid for s in seen_cards)
                    else {})
        for card in active:
            if card.id in taken:
                continue
            if card.id in replaced:  # swapped for a new card in its slot: out from that day
                _close(db, ctx, card, f"replaced in slot {card.slot}", replaced[card.id])
                changed = True
                continue
            last = card.last_seen_at or card.created_at
            if last is not None and now - last >= MISSING_AFTER:
                _close(db, ctx, card, "not reported by the machine for a day")
                changed = True
        db.flush()
        rename(db, ctx, device, now)
    db.flush()
    return changed


def _replaced(active: list[DeviceGpu], taken: set[int], new: set[int], today: date
              ) -> dict[int, date]:
    """{card not in this reading: the day it was replaced}: a newer card is reported in its slot
    now, so it was swapped out, as the owner swapped the 3080 for a 3090 on 2026-12-07 (waiting a
    day for it to go missing named the machine after both cards and kept the old one in the
    books). Newer: found in this very reading, or installed on a later day. A card that drops out
    for a few minutes has no newer card in its slot, and an index that shifts when a card is
    taken out moves a card already known into it, so neither is taken for a swap."""
    out: dict[int, date] = {}
    for card in active:
        if card.id in taken:
            continue
        days = [today if c.id in new else c.installed_on for c in active
                if c.id in taken and c.slot == card.slot and c.uuid and c.uuid != card.uuid
                and (c.id in new or (c.installed_on is not None and card.installed_on is not None
                                     and c.installed_on > card.installed_on))]
        if days:
            out[card.id] = min(d for d in days if d is not None)
    return out


def card_label(model: GpuModel) -> str:
    """How the driver and Clore write it: "NVIDIA GeForce RTX 3080"."""
    if model.manufacturer == "NVIDIA" and model.model_name.split(" ")[0] in ("RTX", "GTX"):
        return f"NVIDIA GeForce {model.model_name}"
    return f"{model.manufacturer} {model.model_name}".strip()


def rename(db: Session, ctx: AuditContext, device: Device, now: datetime) -> None:
    """A graphics machine is named after the card it holds, as every other page names that card
    (services/card_names.py): "RTX 3090 MSI SUPRIM X 1x"."""
    if device.device_type is DeviceType.GPU_RIG:
        card_names.apply(db, ctx)