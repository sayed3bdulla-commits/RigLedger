"""One name for each graphics card, everywhere (the owner, 2026-12-13: «اعادة تسمية كل الكروت
ليكونون ب الاسم ذاته ومايصير فيه تعارضات ابدا»): model, maker, edition and count, as in
"RTX 3090 MSI SUPRIM X 1x".

The maker comes from the card's PCI subsystem when the agent sends it; the edition is what the
owner types (a mark asks for it while it is missing). Machines, their assets and the projects named
after a card all carry that name, so no page shows one card under two names. Two different cards
with the same name are told apart by " #2". A machine's own asset from before its cards were
tracked is linked to the card it was (`Asset.card_id`), so that card is one row and one name.

`apply` brings every stored name in line; it is idempotent and runs with each sync and after an
edit. Partner money is never touched: only names and the link change.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Asset, Device, DeviceGpu, GpuModel, Project
from app.models.common import AssetKind, DeviceType
from app.services import audit
from app.services.audit import AuditContext

# PCI subsystem vendor IDs of the card makers (the low 16 bits of nvidia-smi's pci.sub_device_id).
BRANDS = {
    "1462": "MSI", "1043": "ASUS", "1458": "Gigabyte", "3842": "EVGA", "19DA": "Zotac",
    "1569": "Palit", "10B0": "Gainward", "196E": "PNY", "1B4C": "Galax", "7377": "Colorful",
    "10DE": "NVIDIA", "1849": "ASRock", "1DA2": "Sapphire", "148C": "PowerColor", "1682": "XFX",
}
FOUNDERS = "Founders Edition"  # NVIDIA's own card
OLD_AUTO = re.compile(r"^\d+x \S")  # "1x NVIDIA GeForce RTX 3090", the way Clore names a machine
COUNTED = re.compile(r" \d+x( #\d+)?$")  # "RTX 3090 MSI 1x", this module's way
NOISE = re.compile(r"\b(nvidia|geforce|amd|radeon)\b|^\d+x\b|\b\d+x\b|#\d+|\(\d+\)", re.I)
LONGEST = 120


def brand_from_subsystem(sub_device_id: str | None) -> str | None:
    """"0x38821462" -> "MSI". None for a maker not on the list, or nothing read."""
    text = (sub_device_id or "").strip().lower().removeprefix("0x")
    if len(text) != 8 or any(ch not in "0123456789abcdef" for ch in text):
        return None
    return BRANDS.get(text[4:].upper())


def compose(model: str | None, brand: str | None = None, edition: str | None = None,
            count: int = 1) -> str:
    """"RTX 3090 MSI SUPRIM X 1x"; the maker is left out when the edition already says it."""
    parts = [(model or "GPU").strip()]
    if brand and not (edition and brand.casefold() in edition.casefold()):
        parts.append(brand.strip())
    if edition:
        parts.append(edition.strip())
    return f"{' '.join(p for p in parts if p)} {count}x"[:LONGEST]


def _squash(text: str) -> str:
    return re.sub(r"[\s\-_]+", "", NOISE.sub(" ", text)).casefold()


def looks_named_after(name: str, model: str | None) -> bool:
    """A name the panel gave after a card, not one the owner chose: "1x NVIDIA GeForce RTX 3090",
    "RTX 4080", "RTX 3090 MSI 1x #2"."""
    if OLD_AUTO.match(name) or COUNTED.search(name):
        return True
    return bool(model) and _squash(name) == _squash(model or "")


class Namer:
    """Names for one pass, read once: each card's (by physical card), each machine's, each asset's
    and each card project's."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.models = {m.id: m for m in db.scalars(select(GpuModel))}
        self.devices = {d.id: d for d in db.scalars(select(Device).order_by(Device.id))}
        self.cards = {c.id: c for c in db.scalars(select(DeviceGpu).order_by(DeviceGpu.id))}
        self.assets = {a.id: a for a in db.scalars(select(Asset).order_by(Asset.id))}
        by_device: dict[int, list[DeviceGpu]] = defaultdict(list)
        for c in self.cards.values():
            by_device[c.device_id].append(c)
        self.by_device = by_device
        from app.services.home import card_idents  # here: home imports this module
        self.ident = card_idents(by_device)
        self.rows_of: dict[str, list[DeviceGpu]] = defaultdict(list)
        for c in self.cards.values():
            self.rows_of[self.ident[c.id]].append(c)
        self._names: dict[str, str] | None = None
        self._machine_models: dict[int, str | None] = {}

    # ------------------------------------------------------------ one physical card
    def facts(self, card: DeviceGpu) -> tuple[str | None, str | None, str | None]:
        """(model, brand, edition) of the physical card: what any of its rows knows, latest
        first."""
        rows = sorted(self.rows_of[self.ident[card.id]], key=lambda c: c.id, reverse=True)
        model = next((self.models[c.gpu_model_id].model_name for c in rows
                      if c.gpu_model_id in self.models), None)
        if model is None:  # the driver never named it: the model its machine's name says
            model = self._model_of_machine(rows[0].device_id)
        brand = next((c.brand for c in rows if c.brand), None)
        edition = next((c.edition for c in rows if c.edition), None)
        return model, brand, edition

    def _model_of_machine(self, device_id: int) -> str | None:
        if device_id not in self._machine_models:
            from app.services.cards import recognise  # cards imports this module
            device = self.devices.get(device_id)
            found = None
            for text in ((device.model, device.name) if device is not None else ()):
                found = recognise(self.db, text, None) if text else None
                if found is not None:
                    break
            self._machine_models[device_id] = found.model_name if found else None
        return self._machine_models[device_id]

    def _bases(self) -> dict[str, str]:
        """{card ident or "machine:<id>": its name}, " #n" on all but the first of a name."""
        if self._names is not None:
            return self._names
        raw: dict[str, str] = {}
        first: dict[str, int] = {}
        for ident, rows in self.rows_of.items():
            facts = self.facts(rows[0])
            # A card nothing names (no model, maker or edition) goes by its machine's name.
            raw[ident] = (compose(*facts) if any(facts)
                          else self.devices[max(rows, key=lambda c: c.id).device_id].name)
            first[ident] = min(c.id for c in rows)
        for d in self.devices.values():
            if d.device_type is DeviceType.GPU_RIG and not self.by_device.get(d.id):
                key = f"machine:{d.id}"
                model = self.machine_model(d)
                # A machine whose card is unknown keeps the name it has.
                raw[key] = compose(model, d.manufacturer, d.edition) if model else d.name
                first[key] = -1_000_000 + d.id  # older than any card row
        seen: Counter[str] = Counter()
        out: dict[str, str] = {}
        for key in sorted(raw, key=lambda k: first[k]):
            base = raw[key]
            seen[base.casefold()] += 1
            n = seen[base.casefold()]
            out[key] = base if n == 1 else f"{base} #{n}"[:LONGEST]
        self._names = out
        return out

    def card_name(self, card: DeviceGpu) -> str:
        return self._bases()[self.ident[card.id]]

    def needs_edition(self, card: DeviceGpu) -> bool:
        return self.facts(card)[2] is None

    # ------------------------------------------------------------ machines
    def machine_model(self, device: Device) -> str | None:
        """The card model of a graphics machine with no card rows: its `model`, else the model its
        name or its project's name gives."""
        from app.services.cards import recognise  # cards imports this module
        for text in (device.model, device.name, *self._project_names(device)):
            model = recognise(self.db, text, None) if text else None
            if model is not None:
                return model.model_name
        return device.model

    def _project_names(self, device: Device) -> list[str]:
        ids = {a.project_id for a in self.assets.values()
               if a.device_id == device.id and a.project_id}
        return [p.name for p in self.db.scalars(select(Project).where(Project.id.in_(ids or {-1})))]

    def machine_cards(self, device: Device) -> list[DeviceGpu]:
        """The cards a machine is named after: those in it now, else the last it had."""
        rows = self.by_device.get(device.id, [])
        now = [c for c in rows if c.removed_on is None]
        if now or not rows:
            return now
        last = max(c.removed_on for c in rows if c.removed_on is not None)
        return [c for c in rows if c.removed_on == last]

    def machine_name(self, device: Device) -> str:
        if device.device_type is not DeviceType.GPU_RIG:
            return device.name
        cards = self.machine_cards(device)
        if not cards:
            # A machine whose card is unknown keeps the name it has.
            return (self._bases()[f"machine:{device.id}"] if self.machine_model(device)
                    else device.name)
        if not any(any(self.facts(c)) for c in cards):
            return device.name  # nothing names its cards: the owner's name stays
        if len(cards) == 1:
            return self.card_name(cards[0])
        # Cards not yet split into machines of their own: counted by kind, "RTX 3080 2x".
        kinds = Counter(self.facts(c) for c in cards)
        return " + ".join(sorted(compose(*facts, count=n) for facts, n in kinds.items()))[:LONGEST]

    # ------------------------------------------------------------ assets
    def asset_card(self, asset: Asset) -> DeviceGpu | None:
        card_id = asset.device_gpu_id or asset.card_id
        return self.cards.get(card_id) if card_id else None

    def asset_name(self, asset: Asset) -> str | None:
        """None for an asset that isn't a graphics card or machine (a project's pool, an ASIC)."""
        card = self.asset_card(asset)
        if card is not None:
            return self.card_name(card)
        device = self.devices.get(asset.device_id) if asset.device_id else None
        if device is not None and device.device_type is DeviceType.GPU_RIG:
            return self.machine_name(device)
        return None

    def ident_of_asset(self, asset: Asset) -> str:
        """The physical thing an asset stands for, so rows of one card come together."""
        card = self.asset_card(asset)
        if card is not None:
            return self.ident[card.id]
        return f"machine:{asset.device_id}" if asset.device_id else f"asset:{asset.id}"

    def name_on(self, device_id: int, day: date) -> str:
        """A machine's name as of a day: the card(s) it held then, so a rental of a card since
        swapped out isn't shown under the card that replaced it."""
        device = self.devices.get(device_id)
        if device is None:
            return f"#{device_id}"
        rows = self.by_device.get(device_id, [])
        on = [c for c in rows if (c.installed_on is None or c.installed_on <= day)
              and (c.removed_on is None or c.removed_on > day)]
        if not on:
            legacy = self.legacy().get(device_id)
            first = min((c.installed_on for c in rows if c.installed_on), default=None)
            if legacy is not None and (first is None or day < first):
                on = [legacy]
        names = sorted({self.card_name(c) for c in on})
        return " + ".join(names)[:LONGEST] if names else self.machine_name(device)

    def legacy(self) -> dict[int, DeviceGpu]:
        """{machine id: the card its own asset was}, for the days before its cards were tracked."""
        out: dict[int, DeviceGpu] = {}
        for a in self.assets.values():
            if a.kind is AssetKind.DEVICE and a.device_id and a.card_id in self.cards:
                out[a.device_id] = self.cards[a.card_id]
        return out


def legacy_cards(db: Session) -> dict[int, DeviceGpu]:
    return Namer(db).legacy()


def _link(db: Session, ctx: AuditContext, namer: Namer) -> int:
    """Link a graphics machine's own asset to the card it was before cards were tracked: the one
    card asset of the same project that was ever in that machine, of the model its old name says."""
    from app.services.cards import recognise
    linked = 0
    for a in namer.assets.values():
        device = namer.devices.get(a.device_id) if a.device_id else None
        if (a.kind is not AssetKind.DEVICE or a.card_id is not None or device is None
                or device.device_type is not DeviceType.GPU_RIG or a.project_id is None):
            continue
        model = recognise(db, a.name, None) or recognise(db, device.name, None)
        options = [c for c in (namer.cards.get(b.device_gpu_id) for b in namer.assets.values()
                               if b.kind is AssetKind.GPU_CARD and b.project_id == a.project_id
                               and b.device_gpu_id)
                   if c is not None and any(r.device_id == device.id
                                            for r in namer.rows_of[namer.ident[c.id]])
                   and (model is None or c.gpu_model_id is None
                        or namer.models[c.gpu_model_id].model_name == model.model_name)]
        idents = {namer.ident[c.id] for c in options}
        if len(idents) != 1:
            continue
        card = min(options, key=lambda c: c.id)
        a.card_id = card.id
        audit.record(db, ctx, "update", "asset", a.id, {"card_id": None},
                     {"card_id": card.id, "why": "the machine's asset before its card was tracked"})
        linked += 1
    return linked


def _project_card(namer: Namer, project: Project) -> DeviceGpu | Device | None:
    """The one physical card a graphics project holds, or its one card-less machine."""
    things: dict[str, DeviceGpu | Device] = {}
    for a in namer.assets.values():
        if a.project_id != project.id or a.kind is AssetKind.SHARED_POOL:
            continue
        card = namer.asset_card(a)
        if card is not None:
            things[namer.ident[card.id]] = card
        elif a.device_id in namer.devices:
            device = namer.devices[a.device_id]
            cards = namer.machine_cards(device)
            if cards:
                for c in cards:
                    things[namer.ident[c.id]] = c
            else:
                things[f"machine:{device.id}"] = device
    return next(iter(things.values())) if len(things) == 1 else None


def apply(db: Session, ctx: AuditContext) -> dict[str, int]:
    """Every graphics machine, card asset and card project named the one way. Idempotent."""
    namer = Namer(db)
    linked = _link(db, ctx, namer)
    if linked:
        db.flush()
        namer = Namer(db)
    changed = Counter[str]()

    wanted = {d.id: namer.machine_name(d) for d in namer.devices.values()
              if d.device_type is DeviceType.GPU_RIG}
    moving = [d for d in namer.devices.values() if d.id in wanted and d.name != wanted[d.id]]
    taken = {d.name for d in namer.devices.values() if d.id not in wanted or d not in moving}
    old_names = {d.id: d.name for d in moving}
    for d in moving:  # the name is unique: free them all first, then set
        d.name = f"~{d.id}~"
    db.flush()
    for d in moving:
        name, n = wanted[d.id], 1
        while name in taken:
            n += 1
            name = f"{wanted[d.id]} ({n})"[:LONGEST]
        taken.add(name)
        audit.record(db, ctx, "update", "device", d.id, {"name": old_names[d.id]},
                     {"name": name, "why": "one name for each card"})
        d.name = name
        changed["devices"] += 1
    for d in namer.devices.values():  # a card-less machine keeps the model it was found to be
        if d.device_type is DeviceType.GPU_RIG and not namer.by_device.get(d.id) and not d.model:
            d.model = namer.machine_model(d)

    for p in db.scalars(select(Project).where(Project.kind == "gpu")):
        thing = _project_card(namer, p)
        if thing is None:
            continue
        if isinstance(thing, DeviceGpu):
            name, model = namer.card_name(thing), namer.facts(thing)[0]
        else:
            name, model = namer.machine_name(thing), namer.machine_model(thing)
        if p.name != name and looks_named_after(p.name, model):
            audit.record(db, ctx, "update", "project", p.id, {"name": p.name},
                         {"name": name, "why": "named after its card"})
            p.name = name
            changed["projects"] += 1

    projects = dict(db.execute(select(Project.id, Project.name)).all())
    for a in namer.assets.values():
        name = namer.asset_name(a)
        if name is None and a.kind is AssetKind.SHARED_POOL and a.project_id in projects:
            name = projects[a.project_id]  # a project's pool carries its project's name
        if name is not None and a.name != name:
            a.name = name
            changed["assets"] += 1
    db.flush()
    return dict(changed) | ({"linked": linked} if linked else {})


def _clean(value: str | None) -> str | None:
    return (" ".join(value.split())[:48] or None) if value else None


def set_edition(db: Session, ctx: AuditContext, *, card: DeviceGpu | None = None,
                device: Device | None = None, brand: str | None, edition: str | None) -> str:
    """The owner's maker and edition for a card (every row of that physical card) or a card-less
    machine; every name follows at once. Returns the card's new name."""
    brand, edition = _clean(brand), _clean(edition)
    namer = Namer(db)
    if card is not None:
        rows: Iterable[DeviceGpu] = namer.rows_of[namer.ident[card.id]]
        for row in rows:
            before = {"brand": row.brand, "edition": row.edition}
            row.brand = brand[:32] if brand else None
            row.edition = edition
            audit.record(db, ctx, "update", "device_gpu", row.id, before,
                         {"brand": row.brand, "edition": row.edition})
    elif device is not None:
        before = {"manufacturer": device.manufacturer, "edition": device.edition,
                  "model": device.model}
        device.manufacturer = brand
        device.edition = edition
        device.model = device.model or namer.machine_model(device)
        audit.record(db, ctx, "update", "device", device.id, before,
                     {"manufacturer": brand, "edition": edition, "model": device.model})
    db.flush()
    apply(db, ctx)
    namer = Namer(db)
    if card is not None:
        return namer.card_name(db.get(DeviceGpu, card.id))
    return namer.machine_name(db.get(Device, device.id)) if device is not None else ""
