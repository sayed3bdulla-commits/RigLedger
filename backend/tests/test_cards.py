"""Cards found by the machine's agent: known by their own identity, given a project, taken out
when they are gone."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Asset, DeviceGpu, GpuModel, Project
from app.services import accounting, cards, distribution, project
from app.services.audit import AuditContext
from tests.test_accounting import device

CTX = AuditContext(request_id="test")
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
A, B, C = "GPU-aaaaaaaa-0001", "GPU-bbbbbbbb-0002", "GPU-cccccccc-0003"


def seen(index, uuid, name="NVIDIA GeForce RTX 3090", memory=24576):
    return cards.SeenCard(index, name, uuid, f"00000000:0{index + 1}:00.0", memory)


def installed(db, dev):
    return list(db.scalars(select(DeviceGpu).where(
        DeviceGpu.device_id == dev.id, DeviceGpu.removed_on.is_(None)).order_by(DeviceGpu.id)))


def model_of(db, card):
    return db.get(GpuModel, card.gpu_model_id)


class TestFinding:
    def test_a_new_card_in_a_lower_slot_moves_the_others_without_new_rows(self, db):
        rig = device(db, name="Rig")
        assert cards.detect(db, CTX, rig, [seen(0, A), seen(1, B)], NOW)
        first = {c.uuid: c.id for c in installed(db, rig)}
        # A third card goes in between: the driver now numbers them A=0, C=1, B=2.
        assert cards.detect(db, CTX, rig, [seen(0, A), seen(1, C), seen(2, B)], NOW)
        now = installed(db, rig)
        assert len(now) == 3
        by_uuid = {c.uuid: c for c in now}
        assert by_uuid[A].id == first[A] and by_uuid[B].id == first[B]
        assert by_uuid[B].slot == 2 and by_uuid[C].slot == 1
        assert model_of(db, by_uuid[C]).model_name == "RTX 3090"
        # Nothing changed: no new rows, nothing to recompute.
        assert not cards.detect(db, CTX, rig, [seen(0, A), seen(1, C), seen(2, B)], NOW)

    def test_a_card_entered_by_hand_is_matched_not_doubled(self, db):
        rig = device(db, name="Rig")
        r3090 = db.scalars(select(GpuModel).where(GpuModel.model_name == "RTX 3090")).first()
        db.add(DeviceGpu(device_id=rig.id, gpu_model_id=r3090.id, last_seen_at=NOW))
        db.flush()
        cards.detect(db, CTX, rig, [seen(3, A)], NOW)
        [card] = installed(db, rig)
        assert card.uuid == A and card.slot == 3 and card.gpu_model_id == r3090.id

    def test_the_memory_tells_variants_apart(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A, "NVIDIA GeForce RTX 3060", 12288),
                                    seen(1, B, "NVIDIA GeForce RTX 3060", 8192),
                                    seen(2, C, "NVIDIA GeForce RTX 2080 Ti", 22528)], NOW)
        got = {c.uuid: model_of(db, c) for c in installed(db, rig)}
        assert (got[A].model_name, got[A].vram_gb) == ("RTX 3060", 12)
        assert (got[B].model_name, got[B].vram_gb) == ("RTX 3060", 8)
        assert (got[C].model_name, got[C].vram_gb) == ("RTX 2080 Ti", 22)  # a modded card

    def test_an_older_agent_without_uuids_is_matched_by_slot(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, None)], NOW)
        cards.detect(db, CTX, rig, [seen(0, None)], NOW + timedelta(minutes=1))
        assert len(installed(db, rig)) == 1


class TestGone:
    def test_a_card_missing_for_a_day_leaves_from_the_day_after_it_was_seen(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B)], NOW)
        cards.detect(db, CTX, rig, [seen(0, A)], NOW + timedelta(hours=23))
        assert len(installed(db, rig)) == 2  # a card can drop out for a while
        cards.detect(db, CTX, rig, [], NOW + timedelta(hours=30))
        assert len(installed(db, rig)) == 2  # a reading with no cards says the driver is down
        assert cards.detect(db, CTX, rig, [seen(0, A)], NOW + timedelta(hours=25))
        [left] = [c for c in db.scalars(select(DeviceGpu)) if c.uuid == B]
        assert left.removed_on == accounting.business_day(db, NOW) + timedelta(days=1)

    def test_a_card_swapped_for_a_new_one_leaves_at_once_and_the_name_follows(self, db):
        """The owner swapped the 3080 for a 3090 on 2026-12-07: the machine was named after both
        for a day and the old card stayed in the books. The new card in its slot says it left."""
        rig = device(db, name="RTX 3080 1x")
        r3080 = ("NVIDIA GeForce RTX 3080", 10240)
        cards.detect(db, CTX, rig, [seen(0, A, *r3080)], NOW)
        later = NOW + timedelta(minutes=10)
        assert cards.detect(db, CTX, rig, [seen(0, B)], later)  # the 3090, minutes after
        [left] = [c for c in db.scalars(select(DeviceGpu)) if c.uuid == A]
        assert left.removed_on == accounting.business_day(db, later)  # from the day it was swapped
        [now] = installed(db, rig)
        assert now.uuid == B and model_of(db, now).model_name == "RTX 3090"
        assert rig.name == "RTX 3090 1x"  # one name, the card it has

    def test_a_swap_found_before_this_rule_is_put_right_at_the_next_reading(self, db):
        """On the rig: the 3090 was already on record from 2026-12-07 beside the 3080 from
        2026-11-17. The next reading takes the 3080 out from the day the 3090 came."""
        rig = device(db, name="1x NVIDIA GeForce RTX 3080 + 1x NVIDIA GeForce RTX 3090")
        cards.detect(db, CTX, rig, [seen(0, A, "NVIDIA GeForce RTX 3080", 10240)], NOW)
        swapped_on = accounting.business_day(db, NOW) + timedelta(days=20)
        r3090 = db.scalars(select(GpuModel).where(GpuModel.model_name == "RTX 3090",
                                                  GpuModel.vram_gb == 24)).first()
        db.add(DeviceGpu(device_id=rig.id, gpu_model_id=r3090.id, slot=0, uuid=B,
                         installed_on=swapped_on, last_seen_at=NOW + timedelta(days=20)))
        db.flush()
        cards.detect(db, CTX, rig, [seen(0, B)], NOW + timedelta(days=20, minutes=1))
        [old] = [c for c in db.scalars(select(DeviceGpu)) if c.uuid == A]
        assert old.removed_on == swapped_on
        assert rig.name == "RTX 3090 1x"

    def test_a_card_missing_beside_an_older_one_is_not_a_swap(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B)], NOW)
        # A drops out for a minute and the driver renumbers B to slot 0: B is not newer than A
        cards.detect(db, CTX, rig, [seen(0, B)], NOW + timedelta(minutes=1))
        assert len(installed(db, rig)) == 2

    def test_a_card_moved_to_another_machine_takes_its_project_along(self, db):
        rig, pc = device(db, name="Rig"), device(db, name="PC")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        cards.detect(db, CTX, pc, [seen(0, B, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        [card_a], [card_b] = installed(db, rig), installed(db, pc)
        p1 = project.save_project(db, CTX, None, "Rig", [{"name": "X", "amount_usd": "1"}],
                                  [], [card_a.id])
        p2 = project.save_project(db, CTX, None, "PC", [{"name": "Y", "amount_usd": "1"}],
                                  [], [card_b.id])
        today = accounting.business_day(db, NOW)  # the day of the reading that saw it move
        cards.detect(db, CTX, pc, [seen(0, B, "NVIDIA GeForce RTX 3060", 12288), seen(1, A)],
                     NOW + timedelta(minutes=5))
        db.refresh(card_a)
        assert card_a.removed_on == today and installed(db, rig) == []
        project.sync_ownership(db, CTX)
        moved = next(c for c in installed(db, pc) if c.uuid == A)
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == moved.id)).one()
        assert asset.project_id == p1.id != p2.id


class TestProjects:
    def test_a_new_card_joins_the_project_of_its_model_not_its_machine(self, db):
        rig, pc = device(db, name="Rig"), device(db, name="PC")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        cards.detect(db, CTX, pc, [seen(0, B, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        [card_a], [card_b] = installed(db, rig), installed(db, pc)
        project.save_project(db, CTX, None, "Rig", [{"name": "X", "amount_usd": "1"}],
                             [], [card_a.id])
        p2 = project.save_project(db, CTX, None, "PC", [{"name": "Y", "amount_usd": "1"}],
                                  [], [card_b.id])
        # A 3060 goes into the rig: its machine says Rig, its model says PC. The model wins.
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, C, "NVIDIA GeForce RTX 3060", 12288)],
                     NOW)
        project.sync_ownership(db, CTX)
        new = next(c for c in installed(db, rig) if c.uuid == C)
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == new.id)).one()
        assert asset.project_id == p2.id

    def test_a_card_no_project_holds_leaves_its_part_with_the_machine(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        [card] = installed(db, rig)
        asset = Asset(kind="gpu_card", name="RTX 3090", device_gpu_id=card.id,
                      ownership_method="fixed_percent", notes=distribution.MANAGED)
        db.add(asset)
        db.flush()
        _, card_assets = distribution._asset_maps(db)  # noqa: SLF001
        assert card.id not in card_assets
        asset.notes = None  # a split set by hand still counts
        db.flush()
        _, card_assets = distribution._asset_maps(db)  # noqa: SLF001
        assert card_assets[card.id] == asset.id


R5090 = ("NVIDIA GeForce RTX 5090", 32768)


def asset_of(db, card):
    return db.scalars(select(Asset).where(Asset.device_gpu_id == card.id)).one()


def by_uuid(db, uuid):
    return db.scalars(select(DeviceGpu).where(
        DeviceGpu.uuid == uuid, DeviceGpu.removed_on.is_(None))).one()


def gpu_projects(db):
    return {p.name: p for p in project.active_projects(db, "gpu")}


class TestAutoProjects:
    def clore_rig(self, db, at=NOW):
        """The Clore rig, its 3090 in project P."""
        rig = device(db, name="Clore rig")
        cards.detect(db, CTX, rig, [seen(0, A)], at)
        [r3090] = installed(db, rig)
        p = project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "1"}],
                                 [], [r3090.id])
        return rig, p

    def test_new_model_creates_its_project(self, db):
        from app.models import AuditLog

        rig, p = self.clore_rig(db)
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        made = db.get(Project, asset_of(db, by_uuid(db, B)).project_id)
        assert (made.name, made.kind) == ("RTX 5090", "gpu") and made.id != p.id
        view = {v["id"]: v for v in project.overview(db, "gpu")["projects"]}
        assert view[made.id]["incomplete"] is True
        assert view[made.id]["missing"] == ["contributions", "purchase_price"]
        assert view[p.id]["incomplete"] is False
        assert view[p.id]["missing"] == ["purchase_price"]  # the 3090's price is not entered
        joined = db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "asset",
            AuditLog.entity_id == str(asset_of(db, by_uuid(db, B)).id))).all()
        assert any((e.new_values or {}).get("why") == "new card model" for e in joined)

    def test_model_routes_to_its_project(self, db):
        _rig, p = self.clore_rig(db)
        pc = device(db, name="PC")
        cards.detect(db, CTX, pc, [seen(0, B, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        [r3060] = installed(db, pc)
        project.save_project(db, CTX, None, "Q", [{"name": "Y", "amount_usd": "1"}],
                             [pc.id], [r3060.id])
        other = device(db, name="Other rig")
        cards.detect(db, CTX, other, [seen(0, C)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, C)).project_id == p.id
        assert set(gpu_projects(db)) == {"P", "Q"}

    def test_name_match_routes(self, db):
        rig, _p = self.clore_rig(db)
        named = project.save_project(db, CTX, None, "My RTX 5090 rig",
                                     [{"name": "Y", "amount_usd": "1"}], [], [])
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, B)).project_id == named.id
        assert set(gpu_projects(db)) == {"P", "My RTX 5090 rig"}

    def test_panel_made_project_does_not_take_a_new_rig(self, db):
        rig1 = device(db, name="Rig 1")
        cards.detect(db, CTX, rig1, [seen(0, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert set(gpu_projects(db)) == {"RTX 5090"}
        rig2 = device(db, name="Rig 2", cards=1)  # its card's model is not known yet
        project.sync_ownership(db, CTX)
        held = db.scalars(select(Asset.project_id).where(
            Asset.device_id.in_([rig1.id, rig2.id]))).all()
        assert all(p is None for p in held)

    def test_machine_saved_whole_keeps_its_new_card(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        whole = project.save_project(db, CTX, None, "3090", [{"name": "X", "amount_usd": "1"}],
                                     [rig.id], [])
        [card] = installed(db, rig)
        assert asset_of(db, card).project_id == whole.id
        assert set(gpu_projects(db)) == {"3090"}
        assert project._current_project(db, rig.id) == whole.id  # noqa: SLF001
        assert not project._moved_by_date(db, rig.id)  # noqa: SLF001

    def test_whole_machine_keeps_all_new_cards_of_first_reading(self, db):
        """Placed whole before its first reading, which brings two models no project holds: both
        cards follow the owner's placement, not only the first one (seen: the 3080 of "Rig 3090"
        went to a new "RTX 3080" project)."""
        rig = device(db, name="Rig 3090")
        whole = project.save_project(db, CTX, None, "3090", [{"name": "X", "amount_usd": "1"}],
                                     [rig.id], [])
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, "NVIDIA GeForce RTX 3080", 10240)],
                     NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, A)).project_id == whole.id
        assert asset_of(db, by_uuid(db, B)).project_id == whole.id
        assert set(gpu_projects(db)) == {"3090"}

    def test_whole_machine_does_not_take_a_card_beside_another_projects_card(self, db):
        """One of its cards is in another project: the machine is no longer the owner's whole
        choice, so a new model gets its own project."""
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        [r3090] = installed(db, rig)
        whole = project.save_project(db, CTX, None, "Whole", [{"name": "X", "amount_usd": "1"}],
                                     [rig.id], [])
        other = project.save_project(db, CTX, None, "Other", [{"name": "Y", "amount_usd": "1"}],
                                     [], [r3090.id])
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        got = asset_of(db, by_uuid(db, B)).project_id
        assert got not in (whole.id, other.id)
        assert db.get(Project, got).name == "RTX 5090"

    def test_new_gpu_rig_does_not_join_the_only_project_whole(self, db):
        _clore, p = self.clore_rig(db)
        rig = device(db, name="New rig")  # enrolled: no reading yet, so no cards known
        project.sync_ownership(db, CTX)
        assert db.scalars(select(Asset.project_id).where(
            Asset.device_id == rig.id, Asset.project_id.is_not(None))).all() == []
        cards.detect(db, CTX, rig, [seen(0, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        made = gpu_projects(db)["RTX 5090"]
        assert asset_of(db, by_uuid(db, B)).project_id == made.id != p.id

    def a_3060_beside(self, db, *names):
        for name in names:
            project.save_project(db, CTX, None, name, [{"name": "Y", "amount_usd": "1"}], [], [])
        pc = device(db, name="PC")
        cards.detect(db, CTX, pc, [seen(0, C, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        return db.get(Project, asset_of(db, by_uuid(db, C)).project_id)

    def test_name_match_does_not_take_a_longer_model(self, db):
        got = self.a_3060_beside(db, "RTX 3060 Ti rig")
        assert got.name == "RTX 3060"
        assert set(gpu_projects(db)) == {"RTX 3060 Ti rig", "RTX 3060"}

    def test_name_match_takes_the_model_as_a_whole_word(self, db):
        assert self.a_3060_beside(db, "RTX 3060 Ti rig", "My RTX 3060 rig").name == (
            "My RTX 3060 rig")

    def test_name_match_ignores_case(self, db):
        assert self.a_3060_beside(db, "RTX 3060 Ti rig", "rtx 3060").name == "rtx 3060"

    def two_3090_projects(self, db):
        rig1, rig2 = device(db, name="Rig 1"), device(db, name="Rig 2")
        cards.detect(db, CTX, rig1, [seen(0, A)], NOW)
        cards.detect(db, CTX, rig2, [seen(0, B)], NOW)
        [a], [b] = installed(db, rig1), installed(db, rig2)
        p1 = project.save_project(db, CTX, None, "Alpha", [{"name": "X", "amount_usd": "1"}],
                                  [], [a.id])
        p2 = project.save_project(db, CTX, None, "Beta", [{"name": "Y", "amount_usd": "1"}],
                                  [], [b.id])
        return rig1, p1, p2

    def test_model_in_two_projects_and_no_machine_hint_waits(self, db):
        self.two_3090_projects(db)
        rig3 = device(db, name="Rig 3")
        cards.detect(db, CTX, rig3, [seen(0, C)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, C)).project_id is None
        assert set(gpu_projects(db)) == {"Alpha", "Beta"}

    def test_model_in_two_projects_goes_where_its_machine_is(self, db):
        rig1, p1, _p2 = self.two_3090_projects(db)
        cards.detect(db, CTX, rig1, [seen(0, A), seen(1, C)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, C)).project_id == p1.id

    def test_completing_project_divides_from_first_day(self, db):
        from app.models import Partner
        from tests.test_accounting import allocations, revenue

        today = accounting.business_today(db)
        day1, day2 = today - timedelta(days=2), today - timedelta(days=1)

        def start(day):
            return accounting.make_day_context(db, day).start

        rig, _p = self.clore_rig(db, at=start(day1 - timedelta(days=5)))
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, *R5090)],
                     start(day1) + timedelta(hours=1))
        for day in (day1, day2):
            ctx = accounting.make_day_context(db, day)
            revenue(db, rig, start=ctx.start, end=ctx.end, gross="10")
        project.after_gpu_inventory_change(db, CTX)
        card = by_uuid(db, B)
        assert card.installed_on == day1
        made = db.get(Project, asset_of(db, card).project_id)
        project.save_project(db, CTX, made, "RTX 5090", [{"name": "Z", "amount_usd": "2000"}],
                             [], [card.id])
        z = db.scalars(select(Partner.id).where(Partner.name == "Z")).one()
        assert allocations(db, day=day1).get(z, 0) > 0
        assert allocations(db, day=day2).get(z, 0) > 0
        view = {v["id"]: v for v in project.overview(db, "gpu")["projects"]}
        assert view[made.id]["incomplete"] is False

    def test_second_new_card_of_same_model_joins_the_created_project(self, db):
        rig, _p = self.clore_rig(db)
        cards.detect(db, CTX, rig, [seen(0, A), seen(1, B, *R5090), seen(2, C, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        made = gpu_projects(db)["RTX 5090"]
        assert asset_of(db, by_uuid(db, B)).project_id == made.id
        assert asset_of(db, by_uuid(db, C)).project_id == made.id
        assert set(gpu_projects(db)) == {"P", "RTX 5090"}


def unassigned(db, kind="gpu"):
    return [(u["kind"], u["id"]) for u in project.overview(db, kind)["unassigned"]]


class TestUnassigned:
    """The Projects page notice lists only machines that earn for nobody right now."""

    def test_rigs_whose_cards_are_all_in_projects_are_not_listed(self, db):
        rig, pc = device(db, name="Rig 3090"), device(db, name="Rig 3060")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        cards.detect(db, CTX, pc, [seen(0, C, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        assert set(gpu_projects(db)) == {"RTX 3090", "RTX 3060"}
        assert unassigned(db) == []

    def test_a_card_with_no_project_and_no_machine_owner_lists_its_machine(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        db.add(DeviceGpu(device_id=rig.id, slot=5))  # unknown model: waits for the owner
        db.flush()
        project.after_gpu_inventory_change(db, CTX)
        assert asset_of(db, by_uuid(db, A)).project_id is not None
        assert unassigned(db) == [("device", rig.id)]

    def test_a_card_with_no_project_in_a_machine_placed_whole_is_not_listed(self, db):
        rig = device(db, name="Rig", cards=2)  # unknown models: no card gets a project
        project.save_project(db, CTX, None, "Whole", [{"name": "X", "amount_usd": "1"}],
                             [rig.id], [])
        assert unassigned(db) == []

    def test_a_machine_with_nothing_known_or_released_is_listed(self, db):
        new = device(db, name="New rig")  # no reading yet
        released = device(db, name="Released", cards=1)
        p = project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "1"}],
                                 [released.id], [])
        project.save_project(db, CTX, p, "P", [{"name": "X", "amount_usd": "1"}], [], [])
        assert unassigned(db) == [("device", new.id), ("device", released.id)]

    def test_an_asic_with_no_project_is_listed_on_its_side(self, db):
        from app.models import Device
        from app.models.common import DeviceType

        miner1 = Device(name="Miner 1", device_type=DeviceType.ASIC)
        db.add(miner1)
        db.flush()
        assert unassigned(db, "asic") == [("device", miner1.id)]
        assert unassigned(db, "gpu") == []


class TestAgentUpload:
    def test_the_agent_reports_cards_and_the_panel_adds_them(self, api):
        import hashlib

        with api.session() as s:
            rig = device(s, name="Rig")
            rig.agent_token_hash = hashlib.sha256(b"rig-token").hexdigest()
            s.commit()
            rig_id = rig.id
        headers = {"Authorization": "Bearer rig-token"}
        body = {"gpus": [{"index": 0, "name": "NVIDIA GeForce RTX 3090", "memory_total_mb": 24576,
                          "uuid": A, "bus_id": "00000000:01:00.0", "temp_c": "60"}],
                "uptime_seconds": 100}
        assert api.client.post("/api/telemetry", json=body, headers=headers).status_code == 202
        old_agent = {"gpus": [{"index": 0, "name": "RTX 3090", "temp_c": "61"}]}
        assert api.client.post("/api/telemetry", json=old_agent, headers=headers).status_code == 202
        with api.session() as s:
            [card] = s.scalars(select(DeviceGpu).where(DeviceGpu.device_id == rig_id)).all()
            assert card.uuid == A and card.pci_bus_id == "00000000:01:00.0"


class TestMove:
    def setup_rig(self, db):
        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        old = project.save_project(db, CTX, None, "3090", [{"name": "X", "amount_usd": "1"}],
                                   [rig.id], [])
        new = project.save_project(db, CTX, None, "3080", [{"name": "Y", "amount_usd": "1"}],
                                   [], [])
        return rig, old, new

    def owner_on(self, db, rig, day):
        devices, card_assets = distribution._asset_maps(db)  # noqa: SLF001
        weights = distribution._device_weights(db, rig.id, day, devices, card_assets)  # noqa: SLF001
        [target] = weights
        return db.get(Asset, int(target.split(":")[1])).project_id

    def test_from_a_date_the_machine_earns_for_the_new_project_and_keeps_its_past(self, db):
        rig, old, new = self.setup_rig(db)
        today = accounting.business_today(db)
        start = today - timedelta(days=4)
        [card] = installed(db, rig)
        card.installed_on = today - timedelta(days=30)
        db.flush()
        assert project.move_device(db, CTX, rig, new, start) == 1
        assert self.owner_on(db, rig, start - timedelta(days=1)) == old.id
        assert self.owner_on(db, rig, start) == new.id
        assert self.owner_on(db, rig, today) == new.id
        [now_card] = installed(db, rig)
        assert now_card.uuid == A and now_card.installed_on == start
        view = {p["id"]: p for p in project.overview(db, "gpu")["projects"]}
        assert [r["id"] for r in view[new.id]["rigs"]] == [rig.id]
        assert view[old.id]["rigs"] == [] and view[old.id]["device_ids"] == []
        assert view[new.id]["device_ids"] == [rig.id]

    def test_saving_either_project_afterwards_leaves_the_past_where_it_is(self, db):
        rig, old, new = self.setup_rig(db)
        start = accounting.business_today(db) - timedelta(days=2)
        [card] = installed(db, rig)
        card.installed_on = start - timedelta(days=10)
        db.flush()
        project.move_device(db, CTX, rig, new, start)
        project.save_project(db, CTX, old, "3090", [{"name": "X", "amount_usd": "1"}], [], [])
        project.save_project(db, CTX, new, "3080", [{"name": "Y", "amount_usd": "1"}],
                             [rig.id], [c.id for c in installed(db, rig)])
        assert self.owner_on(db, rig, start - timedelta(days=1)) == old.id
        assert self.owner_on(db, rig, start) == new.id

    def test_a_card_that_arrived_after_the_date_just_joins(self, db):
        rig, old, new = self.setup_rig(db)
        today = accounting.business_today(db)
        [card] = installed(db, rig)
        card.installed_on = today
        db.flush()
        project.move_device(db, CTX, rig, new, today - timedelta(days=3))
        [same] = installed(db, rig)
        assert same.id == card.id
        assert self.owner_on(db, rig, today) == new.id

    def test_moved_machine_new_card_does_not_join_old_partners(self, db):
        """Moved by date from A to B, its card then taken out and a new model put in: the
        whole-machine asset still sits in A (it keeps the days before the move), but the machine
        works for B now, so the new card must not land with A's partners."""
        rig, old, new = self.setup_rig(db)
        today = accounting.business_today(db)
        [card] = installed(db, rig)
        card.installed_on = today - timedelta(days=30)
        db.flush()
        project.move_device(db, CTX, rig, new, today - timedelta(days=2))
        [copy] = installed(db, rig)
        assert asset_of(db, copy).project_id == new.id
        copy.removed_on = today  # the owner recorded the card as taken out
        db.flush()
        cards.detect(db, CTX, rig, [seen(0, B, *R5090)], NOW)
        project.after_gpu_inventory_change(db, CTX)
        got = db.get(Project, asset_of(db, by_uuid(db, B)).project_id)
        assert got.id not in (old.id, new.id)
        assert got.name == "RTX 5090"
        view = {p["id"]: p for p in project.overview(db, "gpu")["projects"]}
        assert view[got.id]["incomplete"] is True

    def test_the_day_cant_be_in_the_future(self, db):
        import pytest

        rig, _old, new = self.setup_rig(db)
        with pytest.raises(project.ProjectError):
            project.move_device(db, CTX, rig, new, accounting.business_today(db)
                                + timedelta(days=1))


class TestNames:
    def test_a_machine_named_after_its_cards_follows_a_card_swap(self, db):
        rig = device(db, name="RTX 3090 1x")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        assert rig.name == "RTX 3090 1x"
        # The 3090 comes out and a 3080 goes in its slot: a swap, so the 3090 leaves the books
        # at once (the owner, 2026-12-07) and the machine is named after the 3080 alone.
        swap = NOW + timedelta(hours=2)
        cards.detect(db, CTX, rig, [seen(0, B, "NVIDIA GeForce RTX 3080", 10240)], swap)
        assert rig.name == "RTX 3080 1x"
        assert [c.uuid for c in installed(db, rig)] == [B]
        cards.detect(db, CTX, rig, [seen(0, B, "NVIDIA GeForce RTX 3080", 10240),
                                    seen(1, C, "NVIDIA GeForce RTX 3080", 10240)], swap)
        assert rig.name == "RTX 3080 2x"

    def test_every_graphics_machine_is_named_after_its_card_the_owners_names_too(self, db):
        """The owner, 2026-12-13: every card by the one name, «ومايصير فيه تعارضات ابدا»."""
        pc = device(db, name="Rig 3060")
        cards.detect(db, CTX, pc, [seen(0, A, "NVIDIA GeForce RTX 3060", 12288)], NOW)
        assert pc.name == "RTX 3060 1x"


class TestMoveBeforeTheCardWasSeen:
    def test_days_before_the_panel_first_saw_the_card_move_too(self, db):
        """The rig's card row was only made today (the panel had never recorded its cards), and
        the owner moves it from four days ago: those four days belong to the new project too."""
        rig = device(db, name="Rig")
        old = project.save_project(db, CTX, None, "3090", [{"name": "X", "amount_usd": "1"}],
                                   [rig.id], [])
        new = project.save_project(db, CTX, None, "3080", [{"name": "Y", "amount_usd": "1"}],
                                   [], [])
        cards.detect(db, CTX, rig, [seen(0, A, "NVIDIA GeForce RTX 3080", 10240)], NOW)
        project.sync_ownership(db, CTX)
        today = accounting.business_today(db)
        [card] = installed(db, rig)
        assert card.installed_on == accounting.business_day(db, NOW)  # first seen in that reading
        start = today - timedelta(days=4)
        project.move_device(db, CTX, rig, new, start)
        owner = TestMove.owner_on
        assert owner(None, db, rig, start - timedelta(days=1)) == old.id
        for back in range(5):
            assert owner(None, db, rig, today - timedelta(days=back)) == new.id

    def test_a_card_left_with_its_old_owners_before_today_gets_the_new_ones(self, db):
        """What the rig had: its card already counted for the new project, but its owners were
        still the old project's until today, so the days before went to the old partners."""
        from app.models import Partner
        from app.services import ownership

        rig = device(db, name="Rig")
        project.save_project(db, CTX, None, "3090", [{"name": "X", "amount_usd": "1"}],
                             [rig.id], [])
        new = project.save_project(db, CTX, None, "3080", [{"name": "Y", "amount_usd": "1"}],
                                   [], [])
        cards.detect(db, CTX, rig, [seen(0, A, "NVIDIA GeForce RTX 3080", 10240)], NOW)
        project.sync_ownership(db, CTX)
        [card] = installed(db, rig)
        asset = db.scalars(select(Asset).where(Asset.device_gpu_id == card.id)).one()
        asset.project_id = new.id  # moved without its old split being dropped
        project.sync_ownership(db, CTX)
        today = accounting.business_today(db)  # Y's split starts here; NOW is always before it
        start = card.installed_on  # moved from the day the panel first recorded the card
        y = db.scalars(select(Partner.id).where(Partner.name == "Y")).one()

        def owners(day):
            return {s.partner_id for s in ownership.ownership_on(db, asset.id, day)}

        assert owners(start) != {y} and owners(today) == {y}
        project.move_device(db, CTX, rig, new, start)
        assert owners(start) == {y} and owners(today) == {y}


class TestRigNow:
    """The Projects page's "machines now": without a fresh platform snapshot the agent's readings
    say whether the machine runs, as the dashboard does."""

    def reading(self, db, rig, at):
        from app.models import TelemetryReading
        from app.models.common import TelemetrySource

        db.add(TelemetryReading(device_id=rig.id, gpu_index=0, measured_at=at,
                                source=TelemetrySource.AGENT, gpu_temp_c=60))
        db.flush()

    def test_a_fresh_reading_says_running(self, db):
        from app.core.timeutil import utcnow

        rig = device(db, name="Rig")
        self.reading(db, rig, utcnow() - timedelta(minutes=1))
        now = project._rig_now(db, rig)  # noqa: SLF001
        assert (now["state"], now["stopped_since"]) == ("running", None)
        assert now["max_temp_c"] == 60

    def test_an_old_reading_says_stopped_since_then(self, db):
        from app.core.timeutil import utcnow

        rig = device(db, name="Rig")
        last = utcnow() - timedelta(minutes=10)
        self.reading(db, rig, last)
        now = project._rig_now(db, rig)  # noqa: SLF001
        assert (now["state"], now["stopped_since"]) == ("stopped", last)

    def test_no_reading_and_no_snapshot_is_unknown(self, db):
        now = project._rig_now(db, device(db, name="Rig"))  # noqa: SLF001
        assert (now["state"], now["stopped_since"]) == ("unknown", None)


class TestLegacyCards:
    """A card asset the panel made before cards routed themselves, still with no project when the
    release came in (migration 0026 marks it MANAGED_LEGACY): it waits for the owner."""

    def legacy_card(self, db, rig, uuid):
        from app.models.common import AssetKind, OwnershipMethod
        from app.services import ownership

        cards.detect(db, CTX, rig, [seen(0, uuid)], NOW)
        card = by_uuid(db, uuid)
        return ownership.create_asset(
            db, CTX, kind=AssetKind.GPU_CARD, name="RTX 3090 #0",
            ownership_method=OwnershipMethod.FIXED_PERCENT, device_gpu_id=card.id,
            notes=distribution.MANAGED_LEGACY)

    def test_routing_skips_it_until_the_owner_places_it(self, db):
        _rig, p = TestAutoProjects().clore_rig(db)  # P holds a 3090: a new 3090 would go there
        old = device(db, name="Old rig")
        asset = self.legacy_card(db, old, C)
        project.after_gpu_inventory_change(db, CTX)
        assert asset.project_id is None
        assert asset.notes == distribution.MANAGED_LEGACY
        offered = {(a["kind"], a["id"]) for a in project.overview(db, "gpu")["assignable"]}
        assert ("card", asset.device_gpu_id) in offered  # the owner can place it
        held = [c for c in project.overview(db, "gpu")["projects"] if c["id"] == p.id][0]
        project.save_project(db, CTX, p, "P", [{"name": "X", "amount_usd": "1"}], [],
                             [*held["card_ids"], asset.device_gpu_id])
        assert asset.project_id == p.id
        assert asset.notes == distribution.MANAGED  # an ordinary managed card from then on

    def test_its_part_stays_with_the_machines_owners(self, db):
        from tests.test_accounting import device_asset, partners

        p1, p2, _p3 = partners(db)
        rig = device(db, name="Old rig")
        machine = device_asset(db, rig, {p1: "60", p2: "40"})
        self.legacy_card(db, rig, C)
        project.sync_ownership(db, CTX)
        devices, card_assets = distribution._asset_maps(db)  # noqa: SLF001
        weights = distribution._device_weights(  # noqa: SLF001
            db, rig.id, accounting.business_today(db), devices, card_assets)
        assert weights == {f"asset:{machine.id}": 1}
        # Its share has owners, so the machine is not earning for nobody.
        assert rig.id not in project._earning_for_nobody(db, "gpu")  # noqa: SLF001


class TestCardPlacedWithHistory:
    def test_putting_its_card_in_a_project_covers_the_machines_earlier_days(self, db):
        """SIM-01: the machine has days on the books from before the panel first saw its card
        (history typed in); putting the card in a project gives those days to it too, as a move
        from the machine's first day would, instead of leaving them to no partner."""
        from tests.test_home import pnl

        rig = device(db, name="Rig")
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        [card] = installed(db, rig)
        seen_on = card.installed_on
        first = seen_on - timedelta(days=10)
        for back in (10, 5):
            pnl(db, rig, seen_on - timedelta(days=back), mining="4")
        p = project.save_project(db, CTX, None, "Mine", [{"name": "X", "amount_usd": "1"}],
                                 [], [card.id])
        assert installed(db, rig)[0].installed_on == first
        for day in (first, seen_on - timedelta(days=5), seen_on):
            assert TestMove.owner_on(None, db, rig, day) == p.id

    def test_days_held_by_another_project_stay_there(self, db):
        from tests.test_home import pnl

        rig = device(db, name="Rig")
        old = project.save_project(db, CTX, None, "Whole", [{"name": "X", "amount_usd": "1"}],
                                   [rig.id], [])
        cards.detect(db, CTX, rig, [seen(0, A)], NOW)
        [card] = installed(db, rig)
        seen_on = card.installed_on
        pnl(db, rig, seen_on - timedelta(days=3), mining="4")
        project.save_project(db, CTX, None, "Mine", [{"name": "Y", "amount_usd": "1"}],
                             [], [card.id])
        assert installed(db, rig)[0].installed_on == seen_on
        assert TestMove.owner_on(None, db, rig, seen_on - timedelta(days=3)) == old.id
