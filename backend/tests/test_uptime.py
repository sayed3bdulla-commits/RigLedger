"""How long a machine has worked: counted from its own readings, stopped by a silence."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models import Asset, Device, DeviceStatusSnapshot, IntegrationAccount, Project
from app.models.common import (
    AssetKind,
    DeviceType,
    OperatingState,
    OwnershipMethod,
    Role,
    TelemetrySource,
)
from app.models.operations import TelemetryReading
from app.services import imports, uptime
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def rig(db, name="Rig-U") -> Device:
    device = Device(name=name, device_type=DeviceType.GPU_RIG)
    db.add(device)
    db.flush()
    return device


def readings(db, device: Device, start: datetime, minutes: int, cards: int = 1,
             booted: datetime | None = None, internet: bool | None = None) -> None:
    """One agent upload a minute, one row per card (as the agent sends them). `booted` gives
    each reading the machine's uptime since then."""
    for m in range(minutes):
        for card in range(cards):
            at = start + m * MIN
            db.add(TelemetryReading(
                device_id=device.id, gpu_index=card, measured_at=at, source=TelemetrySource.AGENT,
                power_w=300, uptime_seconds=int((at - booted).total_seconds()) if booted else None,
                extra={"internet": internet} if internet is not None else None))
    db.flush()


class TestAgent:
    def test_a_steady_rig_counts_every_second_and_is_running_now(self, db):
        device = rig(db)
        readings(db, device, T0, 60, cards=2)  # 00:00 .. 00:59, two cards a minute
        now = T0 + 59 * MIN + timedelta(seconds=40)
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["source"] == "agent" and u["online"] is True
        assert u["running_seconds"] == 59 * 60 + 40  # to this second, not to the last reading
        assert u["percent"] == 100.0 and u["stops"] == 0
        assert u["run_started_at"] == T0 and u["stopped_since"] is None
        assert u["live_until"] == T0 + 59 * MIN + uptime.AGENT_GAP

    def test_a_cut_stops_the_clock_and_a_restart_carries_on(self, db):
        device = rig(db)
        readings(db, device, T0, 30)  # 00:00 .. 00:29, then the power goes
        readings(db, device, T0 + timedelta(hours=1), 30)  # back at 01:00 .. 01:29
        now = T0 + timedelta(hours=1, minutes=29, seconds=30)
        u = uptime.device_uptime(db, device, None, now, now)
        # 00:00 to 00:30 (the last reading speaks for its minute), then 01:00 to now.
        assert u["running_seconds"] == 30 * 60 + 29 * 60 + 30
        assert u["online"] is True and u["stops"] == 1
        assert u["run_started_at"] == T0 + timedelta(hours=1)
        assert u["longest_run_seconds"] == 30 * 60
        assert u["percent"] == round((59 * 60 + 30) * 100 / (89 * 60 + 30), 1)
        # What it lost, and the stop before this run: from 00:30 for half an hour.
        assert u["down_seconds"] == 30 * 60
        assert u["last_stop"] == {"at": T0 + 30 * MIN, "seconds": 30 * 60}

    def test_the_machine_says_when_it_last_started(self, db):
        device = rig(db)
        booted = T0 - timedelta(hours=5)
        readings(db, device, T0, 10, booted=booted)
        now = T0 + 9 * MIN
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["booted_at"] == booted and u["last_stop"] is None

    def test_one_missed_reading_is_not_a_stop_but_a_long_silence_is(self, db):
        device = rig(db)
        readings(db, device, T0, 10)
        readings(db, device, T0 + 12 * MIN, 10)  # 3 minutes from the last: still the same run
        later = T0 + 21 * MIN + timedelta(minutes=10)  # nothing for 10 minutes now
        u = uptime.device_uptime(db, device, None, later, later)
        assert u["online"] is False and u["stops"] == 1
        assert u["running_seconds"] == 22 * 60  # 00:00 to 00:22, the last reading's minute
        assert u["stopped_since"] == T0 + 22 * MIN and u["live_until"] is None

    def test_a_period_counts_only_its_own_time(self, db):
        device = rig(db)
        readings(db, device, T0, 120)
        now = T0 + 119 * MIN
        u = uptime.device_uptime(db, device, T0 + timedelta(hours=1), now, now)
        assert u["running_seconds"] == 59 * 60 and u["window_seconds"] == 59 * 60
        assert u["tracked_from"] == T0  # the first reading ever, whatever the period

    def test_the_panel_being_down_is_not_a_stop_when_the_machine_kept_running(self, db):
        device = rig(db)
        readings(db, device, T0, 30, booted=T0 - timedelta(days=2))
        # The panel was updated for 20 minutes: nothing reached it from anyone, and the rig
        # wasn't restarted (its uptime reaches back past the silence).
        readings(db, device, T0 + 50 * MIN, 30, booted=T0 - timedelta(days=2))
        now = T0 + 79 * MIN + timedelta(seconds=30)
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["stops"] == 0 and u["online"] is True
        assert u["running_seconds"] == 79 * 60 + 30 and u["run_started_at"] == T0

    def test_a_silence_while_the_panel_worked_is_a_stop(self, db):
        device, other = rig(db), rig(db, "Other")
        readings(db, device, T0, 30, booted=T0 - timedelta(days=2))
        readings(db, other, T0 + 35 * MIN, 1)  # the panel was taking readings meanwhile
        readings(db, device, T0 + 50 * MIN, 30, booted=T0 - timedelta(days=2))
        now = T0 + 79 * MIN
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["stops"] == 1 and u["run_started_at"] == T0 + 50 * MIN

    def test_a_restart_is_a_stop_even_while_the_panel_was_down(self, db):
        device = rig(db)
        readings(db, device, T0, 30, booted=T0 - timedelta(days=2))
        readings(db, device, T0 + 50 * MIN, 30, booted=T0 + 48 * MIN)  # booted in the silence
        now = T0 + 79 * MIN
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["stops"] == 1 and u["running_seconds"] == 30 * 60 + 29 * 60

    def test_readings_without_internet_do_not_count(self, db):
        device = rig(db)
        readings(db, device, T0, 30, internet=True)
        readings(db, device, T0 + 30 * MIN, 20, internet=False)  # the rig lost its connection
        readings(db, device, T0 + 50 * MIN, 10, internet=True)
        now = T0 + 59 * MIN
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["stops"] == 1 and u["online"] is True
        assert u["running_seconds"] == 30 * 60 + 9 * 60

    def test_a_machine_that_never_reported(self, db):
        u = uptime.device_uptime(db, rig(db), None, T0, T0)
        assert u["source"] is None and u["running_seconds"] == 0 and u["percent"] is None


class TestPlatform:
    def account(self, db) -> IntegrationAccount:
        account = IntegrationAccount(platform_id=imports.platform_id_for(db, "clore"),
                                     label="clore x", config={})
        db.add(account)
        db.flush()
        return account

    def snap(self, db, account, device, at, online, state=OperatingState.RENTED):
        db.add(DeviceStatusSnapshot(integration_account_id=account.id, external_id="1",
                                    device_id=device.id, captured_at=at, state=state,
                                    online=online))

    def test_no_agent_falls_back_to_the_platform_and_offline_ends_a_run_at_once(self, db):
        device, account = rig(db), self.account(db)
        for q in range(4):  # 00:00, 00:15, 00:30, 00:45 online
            self.snap(db, account, device, T0 + q * 15 * MIN, True)
        self.snap(db, account, device, T0 + 50 * MIN, False)  # seen down at 00:50
        self.snap(db, account, device, T0 + 75 * MIN, True)
        # A pool's word on mining has no online flag and is ignored here.
        db.add(DeviceStatusSnapshot(integration_account_id=account.id, external_id="w",
                                    device_id=device.id, captured_at=T0 + 80 * MIN,
                                    state=OperatingState.STOPPED, online=None))
        db.flush()
        now = T0 + 85 * MIN
        u = uptime.device_uptime(db, device, None, now, now)
        assert u["source"] == "platform" and u["online"] is True
        assert u["running_seconds"] == 50 * 60 + 10 * 60
        assert u["stops"] == 1 and u["run_started_at"] == T0 + 75 * MIN


def side(api, kind):
    """One side's machines from their first reading on (what the partners page's uptime read)."""
    with api.session() as s:
        return uptime.side_uptime(s, kind, None, datetime.now(UTC) + MIN, datetime.now(UTC))


class TestApi:
    def test_one_tile_per_machine_a_side_holds(self, api):
        csrf = logged_in(api, "viewer1", Role.VIEWER)
        assert csrf
        with api.session() as s:
            device = rig(s, "Rig-Tile")
            readings(s, device, datetime.now(UTC) - 5 * MIN, 5)
            project = Project(name="One 3090", kind="gpu")
            s.add(project)
            s.flush()
            s.add(Asset(kind=AssetKind.DEVICE, name="Rig-Tile", device_id=device.id,
                        ownership_method=OwnershipMethod.CONTRIBUTION, project_id=project.id))
            s.commit()
        body = side(api, "gpu")
        [machine] = body["machines"]
        assert machine["name"] == "Rig-Tile" and machine["projects"] == ["One 3090"]
        assert machine["online"] is True and machine["running_seconds"] >= 4 * 60
        assert side(api, "asic")["machines"] == []


def test_a_card_moved_out_is_not_listed_under_its_old_project(api):
    """The owner, 2026-12-13: the 3090's machine was listed under the 3080's and the 4080's projects
    too, because their cards once sat in it."""
    from app.models import DeviceGpu

    csrf = logged_in(api, "viewer2", Role.VIEWER)
    assert csrf
    with api.session() as s:
        device = rig(s, "Rig-Old")
        readings(s, device, datetime.now(UTC) - 5 * MIN, 5)
        gone = DeviceGpu(device_id=device.id, slot=1, removed_on=datetime.now(UTC).date())
        s.add(gone)
        old, mine = Project(name="Old 3080", kind="gpu"), Project(name="Rig-Old", kind="gpu")
        s.add_all([old, mine])
        s.flush()
        s.add_all([
            Asset(kind=AssetKind.GPU_CARD, name="3080", device_gpu_id=gone.id,
                  ownership_method=OwnershipMethod.CONTRIBUTION, project_id=old.id),
            Asset(kind=AssetKind.DEVICE, name="Rig-Old", device_id=device.id,
                  ownership_method=OwnershipMethod.CONTRIBUTION, project_id=mine.id)])
        s.commit()
    body = side(api, "gpu")
    [machine] = [m for m in body["machines"] if m["name"] == "Rig-Old"]
    assert machine["projects"] == ["Rig-Old"]
