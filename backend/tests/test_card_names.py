"""One name for each card, everywhere (the owner, 2026-12-13): "RTX 3090 MSI SUPRIM X 1x", the same
card never on two rows or under two names."""
from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.core.timeutil import utcnow
from app.models import Asset, Device, DeviceGpu, Project
from app.models.common import DeviceStatus, DeviceType, Role
from app.services import accounting, card_names, cards, reports
from tests.test_accounting import CTX, device
from tests.test_cards import NOW, seen
from tests.test_home import pnl
from tests.test_integrations import logged_in
from tests.test_round3_reports import asset_in, new_project

pytestmark = pytest.mark.integration


class TestTheName:
    def test_model_maker_edition_and_count(self):
        assert card_names.compose("RTX 3090", "MSI", "SUPRIM X") == "RTX 3090 MSI SUPRIM X 1x"
        assert card_names.compose("RTX 4080", "MSI") == "RTX 4080 MSI 1x"
        assert card_names.compose("RTX 3060") == "RTX 3060 1x"
        assert card_names.compose("RTX 3080", None, None, 2) == "RTX 3080 2x"
        # the maker isn't said twice when the edition already says it
        assert card_names.compose("RTX 3090", "MSI", "MSI SUPRIM X") == "RTX 3090 MSI SUPRIM X 1x"

    def test_the_maker_from_the_cards_pci_subsystem(self):
        assert card_names.brand_from_subsystem("0x38821462") == "MSI"
        assert card_names.brand_from_subsystem("0x87C11043") == "ASUS"
        assert card_names.brand_from_subsystem("0x147D10DE") == "NVIDIA"
        assert card_names.brand_from_subsystem("0x12345678") is None
        assert card_names.brand_from_subsystem("[N/A]") is None
        assert card_names.brand_from_subsystem(None) is None

    def test_names_the_panel_gave_are_told_from_the_owners(self):
        named = card_names.looks_named_after
        assert named("1x NVIDIA GeForce RTX 3090", "RTX 3090")
        assert named("RTX 4080", "RTX 4080")
        assert named("RTX 3090 MSI 1x #2", "RTX 3090")
        assert not named("مشروع الكروت الجديدة", "RTX 3090")
        assert not named("Rig of Ali", "RTX 3090")


def owners_setup(db):
    """The owner's cards as they were on 2026-12-13: the computer had its 3090 before cards were
    tracked, then a 3080, then the 3090 again; a 4080 machine of its own; the old Rig 3060."""
    today = accounting.business_today(db)
    m3090 = cards.recognise(db, "NVIDIA GeForce RTX 3090", 24576)
    m3080 = cards.recognise(db, "NVIDIA GeForce RTX 3080", 10240)
    m4080 = cards.recognise(db, "NVIDIA GeForce RTX 4080", 16384)
    rig = device(db, "1x NVIDIA GeForce RTX 3090")
    p3090 = new_project(db, "1x NVIDIA GeForce RTX 3090")
    p3080 = new_project(db, "1x NVIDIA GeForce RTX 3080")
    p4080 = new_project(db, "RTX 4080")
    p3060 = new_project(db, "1x NVIDIA GeForce RTX 3060")
    mine = new_project(db, "مشروع الكروت الجديدة")
    before = asset_in(db, p3090, device_id=rig.id, name="1x NVIDIA GeForce RTX 3090")
    c3080 = DeviceGpu(device_id=rig.id, gpu_model_id=m3080.id, slot=0, uuid="GPU-3080",
                      installed_on=today - timedelta(days=20),
                      removed_on=today - timedelta(days=10),
                      purchase_price_usd=D(0))
    c3090 = DeviceGpu(device_id=rig.id, gpu_model_id=m3090.id, slot=0, uuid="GPU-3090",
                      installed_on=today - timedelta(days=10), purchase_price_usd=D(0))
    db.add_all([c3080, c3090])
    db.flush()
    asset_in(db, p3080, card=c3080, name="RTX 3080")
    asset_in(db, p3090, card=c3090, name="RTX 3090")
    own = device(db, "1x NVIDIA GeForce RTX 4080")
    c4080 = DeviceGpu(device_id=own.id, gpu_model_id=m4080.id, slot=1, uuid="GPU-4080",
                      installed_on=today - timedelta(days=5), purchase_price_usd=D(0))
    db.add(c4080)
    db.flush()
    asset_in(db, p4080, card=c4080, name="RTX 4080")
    pc = device(db, "Rig 3060", archived_at=utcnow(), status=DeviceStatus.ARCHIVED)
    asset_in(db, p3060, device_id=pc.id, name="Rig 3060")
    for i in range(30, 0, -1):  # 10 days before cards, 10 with the 3080, 10 with the 3090
        pnl(db, rig, today - timedelta(days=i), rental="1")
    return {"today": today, "rig": rig, "own": own, "pc": pc, "c3090": c3090, "c3080": c3080,
            "c4080": c4080, "before": before, "p3090": p3090, "p3080": p3080, "p4080": p4080,
            "p3060": p3060, "mine": mine}


class TestEverywhere:
    def test_every_card_machine_asset_and_project_gets_the_one_name(self, db):
        s = owners_setup(db)
        changed = card_names.apply(db, CTX)
        assert changed["linked"] == 1
        assert s["before"].card_id == s["c3090"].id  # the machine's old asset was the 3090
        assert (s["rig"].name, s["own"].name, s["pc"].name) == (
            "RTX 3090 1x", "RTX 4080 1x", "RTX 3060 1x")
        assert [s[k].name for k in ("p3090", "p3080", "p4080", "p3060", "mine")] == [
            "RTX 3090 1x", "RTX 3080 1x", "RTX 4080 1x", "RTX 3060 1x", "مشروع الكروت الجديدة"]
        assets = {a.id: a.name for a in db.query(Asset)}
        assert assets[s["before"].id] == "RTX 3090 1x"
        assert card_names.apply(db, CTX) == {}  # nothing left to change

    def test_the_same_card_is_one_row_with_all_its_days(self, db):
        """The 3090's days from before its card was tracked and since it came back: one row."""
        s = owners_setup(db)
        card_names.apply(db, CTX)
        today = s["today"]
        rep = reports.daily_rows(db, today - timedelta(days=30), today - timedelta(days=1),
                                 kind="gpu")
        rows = {r["name"]: r for r in rep["machines"]}
        assert sorted(rows) == ["RTX 3080 1x", "RTX 3090 1x"]
        assert (rows["RTX 3090 1x"]["days"], rows["RTX 3080 1x"]["days"]) == (20, 10)
        assert rows["RTX 3090 1x"]["project"] == "RTX 3090 1x"
        assert rows["RTX 3090 1x"]["edition_of"] == {"card_id": s["c3090"].id,
                                                     "device_id": s["rig"].id}
        total = sum((r["rental_revenue_actual"] for r in rep["machines"]), D(0))
        assert total == rep["totals"]["rental_revenue_actual"] == 30

    def test_a_rental_and_a_day_are_named_after_the_card_that_ran_then(self, db):
        s = owners_setup(db)
        card_names.apply(db, CTX)
        namer = card_names.Namer(db)
        today, rig = s["today"], s["rig"]
        assert namer.name_on(rig.id, today - timedelta(days=15)) == "RTX 3080 1x"
        assert namer.name_on(rig.id, today - timedelta(days=25)) == "RTX 3090 1x"
        assert namer.name_on(rig.id, today) == "RTX 3090 1x"
        detail = reports.day_detail(db, today - timedelta(days=15), kind="gpu")
        assert [d["device_name"] for d in detail["devices"]] == ["RTX 3080 1x"]

    def test_the_owner_types_the_edition_and_every_name_follows(self, db):
        s = owners_setup(db)
        card_names.apply(db, CTX)
        name = card_names.set_edition(db, CTX, card=s["c3090"], brand="MSI", edition="SUPRIM X")
        assert name == "RTX 3090 MSI SUPRIM X 1x"
        assert s["rig"].name == s["p3090"].name == name
        assert db.get(Asset, s["before"].id).name == name
        # a card-less old machine takes its maker and edition on itself
        assert card_names.set_edition(db, CTX, device=s["pc"], brand="Gigabyte",
                                      edition="Eagle") == "RTX 3060 Gigabyte Eagle 1x"
        assert s["p3060"].name == "RTX 3060 Gigabyte Eagle 1x"

    def test_two_cards_of_one_name_are_told_apart(self, db):
        m = cards.recognise(db, "NVIDIA GeForce RTX 3060", 12288)
        a, b = device(db, "A"), device(db, "B")
        for d, uuid in ((a, "GPU-a"), (b, "GPU-b")):
            db.add(DeviceGpu(device_id=d.id, gpu_model_id=m.id, slot=0, uuid=uuid,
                             purchase_price_usd=D(0)))
        db.flush()
        card_names.apply(db, CTX)
        assert (a.name, b.name) == ("RTX 3060 1x", "RTX 3060 1x #2")

    def test_a_card_that_moved_keeps_its_name(self, db):
        """Rows of one physical card (same UUID) in two machines are one card, one name."""
        m = cards.recognise(db, "NVIDIA GeForce RTX 3090", 24576)
        a, b = device(db, "A"), device(db, "B")
        today = accounting.business_today(db)
        old = DeviceGpu(device_id=a.id, gpu_model_id=m.id, slot=0, uuid="GPU-x",
                        installed_on=today - timedelta(days=9),
                        removed_on=today - timedelta(days=3), purchase_price_usd=D(0))
        new = DeviceGpu(device_id=b.id, gpu_model_id=m.id, slot=0, uuid="GPU-x",
                        installed_on=today - timedelta(days=3), purchase_price_usd=D(0))
        db.add_all([old, new])
        db.flush()
        card_names.set_edition(db, CTX, card=new, brand="ASUS", edition="TUF")
        namer = card_names.Namer(db)
        assert namer.card_name(old) == namer.card_name(new) == "RTX 3090 ASUS TUF 1x"
        assert (old.brand, old.edition) == ("ASUS", "TUF")


class TestFromTheCard:
    def test_the_agent_says_who_made_the_card(self, db):
        rig = device(db, "Rig")
        cards.detect(db, CTX, rig, [cards.SeenCard(0, "NVIDIA GeForce RTX 3090", "GPU-m", None,
                                                   24576, "0x38821462")], NOW)
        (card,) = db.query(DeviceGpu).filter(DeviceGpu.device_id == rig.id)
        assert card.brand == "MSI" and card.edition is None
        assert rig.name == "RTX 3090 MSI 1x"
        assert card_names.Namer(db).needs_edition(card)

    def test_what_the_owner_typed_is_kept(self, db):
        rig = device(db, "Rig")
        cards.detect(db, CTX, rig, [seen(0, "GPU-k")], NOW)
        (card,) = db.query(DeviceGpu).filter(DeviceGpu.device_id == rig.id)
        card_names.set_edition(db, CTX, card=card, brand="Zotac", edition="Trinity")
        cards.detect(db, CTX, rig, [cards.SeenCard(0, "NVIDIA GeForce RTX 3090", "GPU-k", None,
                                                   24576, "0x38821462")], NOW)
        assert (card.brand, card.edition) == ("Zotac", "Trinity")

    def test_nvidias_own_card_is_a_founders_edition(self, db):
        rig = device(db, "Rig")
        cards.detect(db, CTX, rig, [cards.SeenCard(0, "NVIDIA GeForce RTX 4080", "GPU-f", None,
                                                   16384, "0x167A10DE")], NOW)
        assert rig.name == "RTX 4080 NVIDIA Founders Edition 1x"


class TestApi:
    def test_the_edition_is_saved_from_the_page(self, api):
        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            m = cards.recognise(s, "NVIDIA GeForce RTX 3090", 24576)
            rig = Device(name="1x NVIDIA GeForce RTX 3090", device_type=DeviceType.GPU_RIG)
            s.add(rig)
            s.flush()
            card = DeviceGpu(device_id=rig.id, gpu_model_id=m.id, slot=0, uuid="GPU-api",
                             purchase_price_usd=D(0))
            s.add(card)
            p = Project(name="1x NVIDIA GeForce RTX 3090", kind="gpu")
            s.add(p)
            s.flush()
            asset_in(s, p, card=card, name="RTX 3090")
            s.commit()
            rig_id, card_id, project_id = rig.id, card.id, p.id
        got = client.http.put(f"/api/devices/{rig_id}/cards/{card_id}/edition",
                              json={"brand": "MSI", "edition": "SUPRIM X"},
                              headers={"X-CSRF-Token": client.csrf})
        assert got.status_code == 200, got.text
        assert got.json() == {"name": "RTX 3090 MSI SUPRIM X 1x"}
        listed = {d["id"]: d for d in client.get("/api/devices").json()}
        assert listed[rig_id]["name"] == "RTX 3090 MSI SUPRIM X 1x"
        (shown,) = listed[rig_id]["cards"]
        assert (shown["name"], shown["brand"], shown["edition"], shown["model"]) == (
            "RTX 3090 MSI SUPRIM X 1x", "MSI", "SUPRIM X", "RTX 3090")
        with api.session() as s:
            assert s.get(Project, project_id).name == "RTX 3090 MSI SUPRIM X 1x"
