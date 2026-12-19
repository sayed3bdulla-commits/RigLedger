"""Round 7: a new user setting the install up (SIM-03). The timezone (or day start) chosen before
any business day was drawn with a chosen one applies from the start of the books: no earlier day
stays in the first zone and no hours fall between two zones' days. A later change applies from
then on."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.models import AppSetting
from app.services import accounting, catalog
from app.services import settings as cfg_service
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_home import pnl

pytestmark = pytest.mark.integration


def bounds(db, day):
    config = cfg_service.accounting_config(db, datetime(day.year, day.month, day.day, tzinfo=UTC))
    return config.timezone


def test_the_first_timezone_choice_counts_from_the_start(db):
    rig = device(db, "Rig")
    pnl(db, rig, date(2026, 11, 1), mining="5")
    catalog.set_setting(db, CTX, "timezone", "America/New_York")
    assert bounds(db, date(2026, 11, 1)) == "America/New_York"
    assert bounds(db, date(2030, 1, 1)) == "America/New_York"
    [row] = db.scalars(select(AppSetting).where(AppSetting.key == "timezone")).all()
    assert row.effective_from == datetime(2000, 1, 1, tzinfo=UTC)
    # Chosen once: a later change starts from now, the past keeps its days.
    later = catalog.set_setting(db, CTX, "timezone", "Europe/Berlin")
    assert later.effective_from > datetime(2026, 1, 1, tzinfo=UTC)
    assert bounds(db, date(2026, 11, 1)) == "America/New_York"


def test_with_nothing_on_the_books_any_change_counts_from_the_start(db):
    catalog.set_setting(db, CTX, "timezone", "America/New_York", effective_from=datetime(
        2026, 12, 1, tzinfo=UTC))
    catalog.set_setting(db, CTX, "timezone", "Asia/Tokyo")
    assert [r.value for r in db.scalars(select(AppSetting).where(
        AppSetting.key == "timezone"))] == ["Asia/Tokyo"]


def test_the_api_works_the_days_out_again(api):
    csrf = logged_in(api)
    with api.session() as s:
        rig = device(s, "Rig")
        pnl(s, rig, date(2026, 11, 1), mining="5")
        s.commit()
    r = api.client.put("/api/settings/timezone", json={"value": "America/New_York"},
                       headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200, r.text
    assert r.json()["effective_from"].startswith("2000-01-01")
    with api.session() as s:
        assert accounting.business_day(s, datetime(2026, 11, 2, 3, tzinfo=UTC)) == date(2026, 11, 1)
