"""Database-level guarantees: idempotent imports, money invariants, estimate/actual
separation, ownership bounds, immutable audit log."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models import (
    Alert,
    Asset,
    AuditLog,
    DailyDevicePnl,
    Device,
    DeviceRate,
    Expense,
    FxRate,
    OwnershipShare,
    Partner,
    Payout,
    Platform,
    Rental,
    RevenueRecord,
    User,
)
from app.models.common import (
    AlertKind,
    AlertSeverity,
    AssetKind,
    DeviceType,
    ExpenseAllocation,
    ExpenseCategory,
    MiningRecognition,
    OwnershipMethod,
    RentalEvidence,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    Role,
)

pytestmark = pytest.mark.integration

T0 = datetime(2026, 10, 1, tzinfo=UTC)
T1 = datetime(2026, 10, 1, 6, tzinfo=UTC)


def platform(db, code="kryptex") -> Platform:
    return db.scalars(select(Platform).where(Platform.code == code)).one()


def device(db, name="Rig-1") -> Device:
    d = Device(name=name, device_type=DeviceType.GPU_RIG)
    db.add(d)
    db.flush()
    return d


def revenue(db, **kw) -> RevenueRecord:
    values = dict(
        platform_id=platform(db).id,
        source_record_id="kryptex:etc:addr:2026-10-01",
        stream=RevenueStream.MINING,
        nature=RevenueNature.ACTUAL,
        source=RevenueSource.PLATFORM_REPORTED,
        period_start=T0,
        period_end=T1,
        currency="ETC",
        gross_amount=D("0.5"),
        fee_amount=D("0.005"),
        net_amount=D("0.495"),
    )
    values.update(kw)
    return RevenueRecord(**values)


def assert_rejected(db, *objects, exc=IntegrityError):
    with pytest.raises(exc):
        with db.begin_nested():
            db.add_all(objects)
            db.flush()


class TestIdempotentImports:
    def test_same_revenue_source_record_cannot_be_inserted_twice(self, db):
        db.add(revenue(db))
        db.flush()
        assert_rejected(db, revenue(db))

    def test_same_source_id_on_other_platform_is_allowed(self, db):
        db.add_all([revenue(db), revenue(db, platform_id=platform(db, "manual").id)])
        db.flush()

    def test_duplicate_payout_txid_rejected(self, db):
        def payout():
            return Payout(platform_id=platform(db).id, source_record_id="tx-abc", coin="ETC",
                          amount=D("1.25"), paid_at=T1, txid="tx-abc")
        db.add(payout())
        db.flush()
        assert_rejected(db, payout())

    def test_duplicate_rental_rejected(self, db):
        def rental():
            return Rental(platform_id=platform(db, "clore").id, source_record_id="srv1:1727740800",
                          started_at=T0, ended_at=T1, status=RentalStatus.COMPLETED,
                          evidence=RentalEvidence.OBSERVED)
        db.add(rental())
        db.flush()
        assert_rejected(db, rental())


class TestRevenueInvariants:
    def test_net_must_equal_gross_minus_fee(self, db):
        assert_rejected(db, revenue(db, net_amount=D("0.5")))

    def test_estimate_source_cannot_be_labelled_actual(self, db):
        assert_rejected(db, revenue(db, source=RevenueSource.HASHRATE_ESTIMATE))

    def test_estimate_source_as_estimate_is_fine(self, db):
        db.add(revenue(db, source=RevenueSource.HASHRATE_ESTIMATE, nature=RevenueNature.ESTIMATE))
        db.flush()

    def test_negative_revenue_only_as_manual_adjustment(self, db):
        neg = dict(gross_amount=D("-1"), fee_amount=D(0), net_amount=D("-1"))
        assert_rejected(db, revenue(db, **neg))
        db.add(revenue(db, source=RevenueSource.MANUAL_ADJUSTMENT, source_record_id="adj-1", **neg))
        db.flush()

    def test_period_must_be_ordered(self, db):
        assert_rejected(db, revenue(db, period_start=T1, period_end=T0))

    def test_usd_value_requires_fx_rate_for_non_usd(self, db):
        assert_rejected(db, revenue(db, usd_net_amount=D("10")))

    def test_numeric_precision_is_preserved(self, db):
        r = revenue(db, gross_amount=D("0.000000000000000123"), fee_amount=D(0),
                    net_amount=D("0.000000000000000123"))
        db.add(r)
        db.flush()
        db.expire(r)
        assert r.net_amount == D("0.000000000000000123")


class TestRentals:
    def test_active_rental_cannot_have_end(self, db):
        assert_rejected(db, Rental(platform_id=platform(db, "clore").id, source_record_id="x",
                                   started_at=T0, ended_at=T1, status=RentalStatus.ACTIVE,
                                   evidence=RentalEvidence.OBSERVED))

    def test_price_requires_period(self, db):
        # Guards against reading a per-day Clore price as per-hour (or vice versa).
        assert_rejected(db, Rental(platform_id=platform(db, "clore").id, source_record_id="y",
                                   started_at=T0, status=RentalStatus.ACTIVE,
                                   evidence=RentalEvidence.OBSERVED, price=D("87.6")))


class TestOwnershipAndAssets:
    def test_percent_above_100_rejected(self, db):
        p = Partner(code="P1", name="Partner 1")
        a = Asset(kind=AssetKind.SHARED_POOL, name="Shared capital",
                  ownership_method=OwnershipMethod.FIXED_PERCENT)
        db.add_all([p, a])
        db.flush()
        assert_rejected(db, OwnershipShare(asset_id=a.id, partner_id=p.id, percent=D("100.5"),
                                           effective_from=date(2026, 1, 1),
                                           method=OwnershipMethod.FIXED_PERCENT))

    def test_device_asset_needs_device(self, db):
        assert_rejected(db, Asset(kind=AssetKind.DEVICE, name="bad",
                                  ownership_method=OwnershipMethod.CONTRIBUTION))

    def test_shared_pool_cannot_point_at_device(self, db):
        d = device(db)
        assert_rejected(db, Asset(kind=AssetKind.SHARED_POOL, name="bad", device_id=d.id,
                                  ownership_method=OwnershipMethod.CONTRIBUTION))


class TestDevices:
    def test_invalid_enum_value_rejected(self, db):
        d = device(db)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text("UPDATE devices SET status = 'broken' WHERE id = :id"), {"id": d.id})

    def test_archived_status_requires_timestamp(self, db):
        d = device(db)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text("UPDATE devices SET status = 'archived' WHERE id = :id"), {"id": d.id})

    def test_negative_costs_rejected(self, db):
        assert_rejected(db, Device(name="Neg", device_type=DeviceType.GPU_RIG,
                                   assembly_cost_usd=D("-1")))

    def test_target_hashrate_needs_unit(self, db):
        d = device(db)
        assert_rejected(db, DeviceRate(device_id=d.id, effective_from=date(2026, 1, 1),
                                       target_hashrate=D("130")))

    def test_one_rate_version_per_day(self, db):
        d = device(db)
        db.add(DeviceRate(device_id=d.id, effective_from=date(2026, 1, 1)))
        db.flush()
        assert_rejected(db, DeviceRate(device_id=d.id, effective_from=date(2026, 1, 1)))

    def test_daily_hours_cannot_exceed_a_day(self, db):
        d = device(db)
        assert_rejected(db, DailyDevicePnl(device_id=d.id, day=date(2026, 10, 1),
                                           rental_hours=D(20), mining_hours=D(6),
                                           mining_recognition=MiningRecognition.PLATFORM_REPORTED))


class TestMisc:
    def test_device_only_expense_needs_device(self, db):
        assert_rejected(db, Expense(incurred_on=date(2026, 10, 1), category=ExpenseCategory.COOLING,
                                    description="fan", amount_usd=D("12.50"),
                                    allocation=ExpenseAllocation.DEVICE_ONLY))

    def test_fx_rate_must_be_positive(self, db):
        assert_rejected(db, FxRate(base="BTC", quote="USD", rate=D(0), as_of=T0, source="manual"))

    def test_username_must_be_lowercase(self, db):
        assert_rejected(db, User(username="Admin", display_name="A", password_hash="x",
                                 role=Role.ADMIN))

    def test_only_one_open_alert_per_dedupe_key(self, db):
        def alert():
            return Alert(kind=AlertKind.TEMPERATURE_HIGH, severity=AlertSeverity.WARNING,
                         dedupe_key="temp:rig1:gpu0", message="GPU 0 at 85C")
        first = alert()
        db.add(first)
        db.flush()
        assert_rejected(db, alert())
        first.resolved_at = T1
        db.flush()
        db.add(alert())  # a new occurrence after resolution is allowed
        db.flush()


class TestAuditLogImmutable:
    def test_insert_allowed_update_and_delete_blocked(self, db):
        entry = AuditLog(action="update", entity_type="device_rates", entity_id="1",
                         old_values={"rental_price": "80"}, new_values={"rental_price": "87.6"})
        db.add(entry)
        db.flush()
        for stmt in ("UPDATE audit_log SET action = 'x' WHERE id = :id",
                     "DELETE FROM audit_log WHERE id = :id"):
            with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
                db.execute(text(stmt), {"id": entry.id})

    def test_truncate_blocked(self, db):
        with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
            db.execute(text("TRUNCATE audit_log"))

    def test_user_with_audit_history_cannot_be_deleted(self, db):
        u = User(username="editor1", display_name="E", password_hash="x", role=Role.EDITOR)
        db.add(u)
        db.flush()
        db.add(AuditLog(action="create", entity_type="device", entity_id="1", user_id=u.id))
        db.flush()
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text("DELETE FROM users WHERE id = :id"), {"id": u.id})
