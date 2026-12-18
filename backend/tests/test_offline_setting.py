""""Mark a machine offline after" (R4-D): one setting, 5/10/15/30/60 minutes (10 by default, the
rule Salad machines followed), drives every running/stopped state the panel reads from a machine's
readings; and the settings show data collection as last seen (read-only)."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.core.timeutil import utcnow
from app.models import AuditLog, SyncRun, TelemetryReading
from app.models.common import Role, SyncStatus, TelemetrySource
from app.services import catalog, home, project, salad
from app.services import settings as cfg_service
from tests.test_auth_api import logged_in
from tests.test_salad import CTX, mark, rig

pytestmark = pytest.mark.integration


def reading(db, dev, ago_minutes, *, watts=300, util=100):
    db.add(TelemetryReading(device_id=dev.id, gpu_index=0,
                            measured_at=utcnow() - timedelta(minutes=ago_minutes),
                            source=TelemetrySource.AGENT, power_w=D(watts),
                            utilization_percent=D(util)))
    db.flush()


def offline_after(db, minutes):
    catalog.set_setting(db, CTX, "machine_offline_minutes", minutes,
                        effective_from=utcnow() - timedelta(minutes=1))


def test_the_default_is_ten_minutes(db):
    assert cfg_service.offline_after(db) == timedelta(minutes=10)


def test_a_salad_machine_is_stopped_after_the_setting(db):
    dev = rig(db, "Salad state")
    mark(db, dev, from_day=utcnow().date() - timedelta(days=2), now=utcnow())
    reading(db, dev, 12)
    assert salad.machine_state(db, dev.id, utcnow()) == "stopped"  # 12 > 10
    offline_after(db, 15)
    assert salad.machine_state(db, dev.id, utcnow()) == "salad"
    offline_after(db, 5)
    reading(db, dev, 7)
    assert salad.machine_state(db, dev.id, utcnow()) == "stopped"


def test_power_now_and_the_machines_state_follow_it(db):
    dev = rig(db, "Agent state")
    reading(db, dev, 7)
    key = next(c["key"] for c in home.view(db, "gpu", 7, utcnow())["power"]["cards"])

    def card():
        return next(c for c in home.view(db, "gpu", 7, utcnow())["power"]["cards"]
                    if c["key"] == key)

    assert card()["watts"] == 300 and card()["stopped_since"] is None  # 7 <= 10
    assert project._rig_now(db, dev)["state"] == "running"  # noqa: SLF001
    offline_after(db, 5)
    assert card()["watts"] is None and card()["stopped_since"] is not None
    assert project._rig_now(db, dev)["state"] == "stopped"  # noqa: SLF001


def test_only_the_listed_choices_are_kept(db):
    for bad in (0, 3, 7, 61, "10", True, 10.0):
        with pytest.raises(catalog.CatalogError), db.begin_nested():
            catalog.set_setting(db, CTX, "machine_offline_minutes", bad)
    for good in (5, 15, 30, 60):
        offline_after(db, good)
        assert cfg_service.offline_after(db) == timedelta(minutes=good)


def test_the_settings_route(api):
    csrf = logged_in(api, "owner1", Role.ADMIN)
    got = api.client.get("/api/settings").json()
    assert got["machine_offline_minutes"] == 10
    assert got["collection"] == {"auto_sync": False, "interval_minutes": 15, "last_run_at": None}
    changed = api.client.put("/api/settings/machine_offline_minutes", json={"value": 30},
                             headers={"X-CSRF-Token": csrf})
    assert changed.status_code == 200, changed.text
    assert api.client.get("/api/settings").json()["machine_offline_minutes"] == 30
    refused = api.client.put("/api/settings/machine_offline_minutes", json={"value": 20},
                             headers={"X-CSRF-Token": csrf})
    assert refused.status_code == 422
    with api.session() as s:
        assert s.scalar(select(AuditLog.id).where(
            AuditLog.entity_type == "app_setting",
            AuditLog.entity_id == "machine_offline_minutes")) is not None
        s.add(SyncRun(job="machines.read", started_at=utcnow(), finished_at=utcnow(),
                      status=SyncStatus.SUCCESS))
        s.commit()
    collection = api.client.get("/api/settings").json()["collection"]
    assert collection["auto_sync"] is True and collection["last_run_at"] is not None


def test_a_viewer_cannot_change_it(api):
    csrf = logged_in(api, "viewer9", Role.VIEWER)
    assert api.client.put("/api/settings/machine_offline_minutes", json={"value": 30},
                          headers={"X-CSRF-Token": csrf}).status_code == 403
