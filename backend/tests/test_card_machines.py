"""A card split off into a machine of its own (the owner, 2026-12-09): the rig's 3090 and 4080
sit in one computer, each with its own miner and partners. Each is its own machine; a rental of the
whole computer is shared by each card's market price."""

import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import (
    Device,
    DeviceGpu,
    DevicePlatformLink,
    IntegrationAccount,
    RevenueRecord,
    TelemetryReading,
)
from app.models.common import PlatformRole, RevenueNature, RevenueSource, RevenueStream
from app.services import accounting, card_machines, cards, imports
from app.services.audit import AuditContext
from tests.test_accounting import device

pytestmark = pytest.mark.integration

CTX = AuditContext(request_id="test")
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
A, B = "GPU-3090-aaaa", "GPU-4080-bbbb"
R3090 = cards.SeenCard(0, "NVIDIA GeForce RTX 3090", A, "00000000:01:00.0", 24576)
R4080 = cards.SeenCard(1, "NVIDIA GeForce RTX 4080", B, "00000000:02:00.0", 16384)


def rig(db):
    computer = device(db, name="1x NVIDIA GeForce RTX 3090 + 1x NVIDIA GeForce RTX 4080")
    cards.detect(db, CTX, computer, [R3090, R4080], NOW)
    return computer


def card(db, uuid):
    return db.scalars(select(DeviceGpu).where(DeviceGpu.uuid == uuid,
                                              DeviceGpu.removed_on.is_(None))).one()


class TestSplit:
    def test_the_card_becomes_its_own_machine_and_the_computer_keeps_the_rest(self, db):
        computer = rig(db)
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        assert machine.name == "RTX 4080 1x"
        assert machine.host_device_id == computer.id
        assert card(db, B).device_id == machine.id and card(db, A).device_id == computer.id
        cards.rename(db, CTX, computer, NOW)
        assert computer.name == "RTX 3090 1x"  # one name, the card it has
        with pytest.raises(card_machines.SplitError):  # the last card is already on its own
            card_machines.split_card(db, CTX, card(db, A), NOW.date())

    def test_the_agents_readings_go_to_the_machine_holding_each_card(self, db):
        computer = rig(db)
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        routed = card_machines.route(db, computer, [R3090, R4080])
        assert routed == {computer.id: [R3090], machine.id: [R4080]}

    def test_a_whole_computer_rental_is_shared_by_each_cards_weight(self, db):
        computer = rig(db)
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        computer.rental_weight, machine.rental_weight = D("0.20"), D("0.30")  # $/h of each
        db.flush()
        day = accounting.business_day(db, NOW)
        ctx = accounting.make_day_context(db, day, NOW + timedelta(days=2))
        db.add(RevenueRecord(
            platform_id=imports.platform_id_for(db, "clore"), source_record_id="clore-wallet:1:1",
            device_id=computer.id, stream=RevenueStream.RENTAL, nature=RevenueNature.ACTUAL,
            source=RevenueSource.PLATFORM_REPORTED, period_start=ctx.start + timedelta(hours=1),
            period_end=ctx.start + timedelta(hours=1), currency="USD", gross_amount=D(10),
            fee_amount=D(0), net_amount=D(10), usd_net_amount=D(10)))
        db.flush()
        assert card_machines.rental_share(db, machine, day) == D("0.6")
        host_day = accounting.compute_device_day(db, computer, ctx)
        own_day = accounting.compute_device_day(db, machine, ctx)
        assert host_day.rental_revenue_actual == D("4.00000000")
        assert own_day.rental_revenue_actual == D("6.00000000")
        assert own_day.inputs["rental_share"]

    def test_a_computer_nobody_split_keeps_all_of_its_rental(self, db):
        computer = rig(db)
        assert card_machines.rental_share(db, computer, NOW.date()) == 1


class TestMiners:
    def account(self, db, worker_address="prl1x"):
        a = IntegrationAccount(platform_id=imports.platform_id_for(db, "kryptex"),
                               label=f"PRL {worker_address}",
                               config={"coin": "prl", "address": worker_address})
        db.add(a)
        db.flush()
        return a

    def test_a_worker_named_after_its_card_finds_its_machine(self, db):
        computer = rig(db)
        assert card_machines.device_for_worker(db, "rig3090", NOW.date()).id == computer.id
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        assert card_machines.device_for_worker(db, "rig4080", NOW.date()).id == machine.id
        assert card_machines.device_for_worker(db, "rig3090", NOW.date()).id == computer.id
        assert card_machines.device_for_worker(db, "rental1", NOW.date()) is None

    def test_the_cards_miner_moves_with_it_when_split(self, db):
        computer = rig(db)
        account = self.account(db)
        db.add(DevicePlatformLink(device_id=computer.id, integration_account_id=account.id,
                                  role=PlatformRole.MINING, external_id="rig4080",
                                  active_from=NOW.date()))
        db.add(DevicePlatformLink(device_id=computer.id, integration_account_id=self.account(
            db, "prl1y").id, role=PlatformRole.MINING, external_id="rig3090",
            active_from=NOW.date()))
        db.flush()
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        links = {link.external_id: link.device_id for link in db.scalars(select(
            DevicePlatformLink))}
        assert links == {"rig4080": machine.id, "rig3090": computer.id}


class TestAgentUpload:
    def test_one_upload_feeds_both_machines(self, api):
        with api.session() as s:
            computer = rig(s)
            computer.agent_token_hash = hashlib.sha256(b"rig-token").hexdigest()
            machine = card_machines.split_card(s, CTX, card(s, B), NOW.date())
            s.commit()
            computer_id, machine_id = computer.id, machine.id
        body = {"gpus": [
            {"index": 0, "name": "NVIDIA GeForce RTX 3090", "memory_total_mb": 24576, "uuid": A,
             "temp_c": "60", "power_w": "220"},
            {"index": 1, "name": "NVIDIA GeForce RTX 4080", "memory_total_mb": 16384, "uuid": B,
             "temp_c": "65", "power_w": "250"}]}
        got = api.client.post("/api/telemetry", json=body,
                              headers={"Authorization": "Bearer rig-token"})
        assert got.status_code == 202, got.text
        with api.session() as s:
            by_device = {r.device_id: r.power_w for r in s.scalars(select(TelemetryReading))}
            assert by_device == {computer_id: D(220), machine_id: D(250)}
            assert s.get(Device, machine_id).name == "RTX 4080 1x"
            assert len(s.scalars(select(DeviceGpu).where(
                DeviceGpu.removed_on.is_(None))).all()) == 2  # nothing doubled

    def test_a_second_card_becomes_its_own_machine_by_itself(self, api):
        """The owner, 2026-12-10: never merge cards. The first upload that shows a second card
        splits it off, with no button to press; the miner named after it goes with it."""
        with api.session() as s:
            computer = device(s, name="RTX 3090 1x")
            computer.agent_token_hash = hashlib.sha256(b"rig-token").hexdigest()
            kryptex = imports.platform_id_for(s, "kryptex")
            accounts = []
            for address in ("prl1a", "prl1b"):
                a = IntegrationAccount(platform_id=kryptex, label=f"PRL {address}",
                                       config={"coin": "prl", "address": address})
                s.add(a)
                accounts.append(a)
            s.flush()
            s.add_all([DevicePlatformLink(device_id=computer.id, integration_account_id=a.id,
                                          role=PlatformRole.MINING, external_id=w,
                                          active_from=datetime.now(UTC).date())
                       for a, w in zip(accounts, ("rig3090", "rig4080"), strict=True)])
            s.commit()
            computer_id = computer.id
        body = {"gpus": [
            {"index": 0, "name": "NVIDIA GeForce RTX 3090", "memory_total_mb": 24576, "uuid": A,
             "power_w": "220"},
            {"index": 1, "name": "NVIDIA GeForce RTX 4080", "memory_total_mb": 16384, "uuid": B,
             "power_w": "250"}]}
        got = api.client.post("/api/telemetry", json=body,
                              headers={"Authorization": "Bearer rig-token"})
        assert got.status_code == 202, got.text
        with api.session() as s:
            machines = {d.name: d.id for d in s.scalars(select(Device))}
            assert set(machines) == {"RTX 3090 1x", "RTX 4080 1x"}
            own = machines["RTX 4080 1x"]
            assert s.get(Device, own).host_device_id == computer_id
            by_device = {r.device_id: r.power_w for r in s.scalars(select(TelemetryReading))}
            assert by_device == {computer_id: D(220), own: D(250)}
            links = {lk.external_id: lk.device_id for lk in s.scalars(select(DevicePlatformLink))}
            assert links == {"rig3090": computer_id, "rig4080": own}
        # the next upload changes nothing: each card is already on its own
        assert api.client.post("/api/telemetry", json=body,
                               headers={"Authorization": "Bearer rig-token"}).status_code == 202
        with api.session() as s:
            assert len(s.scalars(select(Device)).all()) == 2


class TestPastDays:
    """The owner, 2026-12-10: a 4080 put in on the 9th showed earnings back in November. A card
    machine starts on its card's day; the computer keeps all of its rentals before that."""

    def setup_rig(self, db):
        computer = device(db, name="RTX 3090 1x")
        cards.detect(db, CTX, computer, [R3090], NOW - timedelta(days=10))
        card(db, A).installed_on = NOW.date() - timedelta(days=10)
        cards.detect(db, CTX, computer, [R3090, R4080], NOW)
        db.flush()
        machine = card_machines.split_card(db, CTX, card(db, B), NOW.date())
        early = NOW.date() - timedelta(days=5)
        ctx = accounting.make_day_context(db, early, NOW)
        db.add(RevenueRecord(
            platform_id=imports.platform_id_for(db, "clore"), source_record_id="clore-wallet:1:2",
            device_id=computer.id, stream=RevenueStream.RENTAL, nature=RevenueNature.ACTUAL,
            source=RevenueSource.PLATFORM_REPORTED, period_start=ctx.start + timedelta(hours=1),
            period_end=ctx.start + timedelta(hours=1), currency="USD", gross_amount=D(10),
            fee_amount=D(0), net_amount=D(10), usd_net_amount=D(10)))
        db.flush()
        return computer, machine, early

    def test_a_card_machine_has_no_days_before_its_card(self, db):
        from app.models import DailyDevicePnl

        computer, machine, early = self.setup_rig(db)
        assert machine.commissioned_on == NOW.date()
        assert card_machines.rental_share(db, machine, early) == 0
        assert card_machines.rental_share(db, computer, early) == 1
        rows = {r.device_id: r for r in accounting.compute_day(db, early, NOW)}
        assert machine.id not in rows
        assert rows[computer.id].rental_revenue_actual == D("10.00000000")
        assert "rental_share" not in rows[computer.id].inputs
        assert not db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == machine.id, DailyDevicePnl.day < NOW.date())).all()

    def test_a_machine_split_before_the_fix_is_repaired(self, db):
        from app.models import DailyDevicePnl

        computer, machine, early = self.setup_rig(db)
        machine.commissioned_on = None  # as the first card machines were made
        accounting.compute_day(db, early, NOW)
        assert db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == machine.id, DailyDevicePnl.day == early)).first()
        assert card_machines.repair(db, CTX) == early
        assert machine.commissioned_on == NOW.date()
        assert not db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == machine.id, DailyDevicePnl.day < NOW.date())).all()
        assert card_machines.repair(db, CTX) is None  # once is enough


class TestCardNames:
    def test_a_card_has_one_name_in_the_chart(self, db):
        """«RTX 3090 · 1x NVIDIA GeForce RTX 3090» was one name too many: a machine of one card
        names it after itself, and the 3080 it held before is named after the 3080."""
        from app.services import home

        computer, machine, _early = TestPastDays().setup_rig(db)
        old = card(db, A)
        old.gpu_model_id = cards.recognise(db, "NVIDIA GeForce RTX 3080", 10240).id
        old.removed_on = NOW.date() - timedelta(days=2)
        db.add(DeviceGpu(device_id=computer.id, gpu_model_id=cards.recognise(
            db, "NVIDIA GeForce RTX 3090", 24576).id, slot=0, uuid="GPU-new-3090",
            installed_on=NOW.date() - timedelta(days=2)))
        db.flush()
        by_device = {d.id: list(db.scalars(select(DeviceGpu).where(DeviceGpu.device_id == d.id)))
                     for d in (computer, machine)}
        names = home._card_names(db, by_device, {computer.id: computer, machine.id: machine},  # noqa: SLF001
                                 NOW.date() - timedelta(days=30), NOW.date())
        got = {c.uuid: names[c.id] for cs in by_device.values() for c in cs}
        assert got == {A: "RTX 3080 1x", "GPU-new-3090": computer.name,
                       B: "RTX 4080 1x"}
