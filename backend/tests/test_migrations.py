"""Migrations build the exact schema the models describe, are reversible, and seed the
reference data (platforms, NVIDIA catalog, default settings)."""

from decimal import Decimal
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text

import app.models  # noqa: F401
from app.db.base import Base
from app.models import AppSetting, FxRate, GpuModel, Platform, ReferenceHashrate
from tests.conftest import alembic_config

pytestmark = pytest.mark.integration


def test_all_model_tables_exist(migrated_engine):
    tables = set(inspect(migrated_engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert "alembic_version" in tables


def test_models_and_migrations_do_not_drift(migrated_engine):
    with migrated_engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"compare_type": True, "compare_server_default": True}
        )
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"models differ from migrations: {diff}"


def test_downgrade_to_base_and_upgrade_again(db_url, migrated_engine):
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    remaining = set(inspect(migrated_engine).get_table_names()) - {"alembic_version"}
    assert remaining == set()
    with migrated_engine.connect() as conn:
        fn = conn.execute(text("SELECT 1 FROM pg_proc WHERE proname = 'audit_log_immutable'"))
        assert fn.first() is None
    command.upgrade(cfg, "head")
    assert set(Base.metadata.tables) <= set(inspect(migrated_engine).get_table_names())


class TestSeed:
    def test_platforms(self, db):
        codes = set(db.scalars(select(Platform.code)))
        assert codes == {"clore", "kryptex", "lan", "manual", "salad"}

    def test_nvidia_catalog_covers_3060_to_5090(self, db):
        models = db.scalars(select(GpuModel).where(GpuModel.is_builtin)).all()
        assert len(models) == 27
        names = {m.model_name for m in models}
        for required in ("RTX 3060", "RTX 3090 Ti", "RTX 4090", "RTX 5080", "RTX 5090"):
            assert required in names
        assert all(m.manufacturer == "NVIDIA" for m in models)
        assert all(m.spec_source and m.spec_as_of for m in models)

    def test_variants_are_distinguished_by_vram(self, db):
        rows = db.execute(
            select(GpuModel.vram_gb, GpuModel.reference_power_w)
            .where(GpuModel.model_name == "RTX 3080")
            .order_by(GpuModel.vram_gb)
        ).all()
        assert rows == [(10, 320), (12, 350)]

    def test_rtx_5090_reference_spec(self, db):
        m = db.scalars(select(GpuModel).where(GpuModel.model_name == "RTX 5090")).one()
        assert (m.vram_gb, m.memory_type, m.reference_power_w) == (32, "GDDR7", 575)

    def test_no_reference_hashrate_is_built_in(self, db):
        """The one seeded reference (a single card on a single coin) only served the hashrate
        estimate, removed in 0044: each owner adds what they need."""
        assert db.scalars(select(ReferenceHashrate)).all() == []

    def test_default_settings(self, db):
        settings = {s.key: s.value for s in db.scalars(select(AppSetting))}
        assert settings["timezone"] == "Asia/Bahrain"
        assert settings["base_currency"] == "USD"
        assert settings["rounding_policy"] == "half_up"
        assert settings["sync_interval_minutes"] == 60

    def test_local_currency_peg_rate(self, db):
        fx = db.scalars(select(FxRate).where(FxRate.base == "LOCAL")).one()
        assert fx.quote == "USD"
        assert abs(fx.rate * Decimal("0.376") - 1) < Decimal("1e-15")


def test_0026_freezes_legacy_unassigned_cards_and_reverts(db_url, migrated_engine):
    """Only a managed card asset with no project and not archived is marked legacy; the
    downgrade turns it back into an ordinary managed one."""
    from datetime import UTC, datetime

    from sqlalchemy import delete, insert, select
    from sqlalchemy.orm import Session

    from app.models import Asset, Device, DeviceGpu, Project
    from app.models.common import AssetKind, DeviceType, OwnershipMethod
    from app.services.distribution import MANAGED, MANAGED_LEGACY

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0025")
    # Only the columns 0025 has: the models have gained some since (host_device_id in 0037; a
    # card's brand and edition and an asset's card_id in 0039), so rows go in table by table.
    devices, cards, assets_t = Device.__table__, DeviceGpu.__table__, Asset.__table__
    with Session(migrated_engine) as s:
        rig_id = s.execute(insert(devices).values(
            name="Legacy migration rig", device_type=DeviceType.GPU_RIG.value)
            .returning(devices.c.id)).scalar_one()
        # A project's archive columns came in 0043: only the old ones go in.
        held = SimpleNamespace(id=s.execute(insert(Project.__table__).values(
            name="Legacy migration project", kind="gpu").returning(Project.__table__.c.id))
            .scalar_one())
        gpus = [s.execute(insert(cards).values(device_id=rig_id, slot=i)
                          .returning(cards.c.id)).scalar_one() for i in range(4)]
        card_kind = OwnershipMethod.FIXED_PERCENT.value

        def card(i, notes=MANAGED, **kw):
            return {"kind": AssetKind.GPU_CARD.value, "name": f"card {i}",
                    "device_gpu_id": gpus[i], "ownership_method": card_kind, "notes": notes,
                    "device_id": None, "project_id": None, "archived_at": None, **kw}

        rows = {
            "legacy": card(0),
            "archived": card(1, archived_at=datetime(2026, 1, 1, tzinfo=UTC)),
            "placed": card(2, project_id=held.id),
            "by_hand": card(3, notes=None),
            "machine": {**card(0), "kind": AssetKind.DEVICE.value, "name": "rig",
                        "device_gpu_id": None, "device_id": rig_id},
        }
        ids = {k: s.execute(insert(assets_t).values(**v).returning(assets_t.c.id)).scalar_one()
               for k, v in rows.items()}
        s.commit()
        try:
            command.upgrade(cfg, "0026")

            def notes():
                got = dict(s.execute(select(assets_t.c.id, assets_t.c.notes)
                                     .where(assets_t.c.id.in_(ids.values()))).all())
                s.commit()
                return {k: got[i] for k, i in ids.items()}

            assert notes() == {"legacy": MANAGED_LEGACY, "archived": MANAGED, "placed": MANAGED,
                               "by_hand": None, "machine": MANAGED}
            command.downgrade(cfg, "0025")
            assert notes() == {"legacy": MANAGED, "archived": MANAGED, "placed": MANAGED,
                               "by_hand": None, "machine": MANAGED}
        finally:
            s.rollback()
            s.execute(delete(assets_t).where(assets_t.c.id.in_(ids.values())))
            s.execute(delete(cards).where(cards.c.device_id == rig_id))
            s.execute(delete(devices).where(devices.c.id == rig_id))
            s.execute(delete(Project).where(Project.id == held.id))
            s.commit()
            command.upgrade(cfg, "head")


def test_0041_leaves_what_was_settled_or_sold_before_coins_followed_their_price(
        db_url, migrated_engine):
    """Closed months and pay-everything presses made before 2026-12-15 keep their coins at book;
    sales entered before keep counting the old way. Other payments, and voided ones, are left."""
    from datetime import UTC, date, datetime

    from sqlalchemy import delete, insert
    from sqlalchemy.orm import Session

    from app.models import Partner, PartnerTransaction, Project, WalletSale
    from app.models.common import WithdrawalKind

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0040")
    pays, sales = PartnerTransaction.__table__, WalletSale.__table__
    with Session(migrated_engine) as s:
        who = Partner(code="MIG0041", name="Migration 0041 partner")
        s.add(who)
        s.flush()
        # A project's archive columns came in 0043: only the old ones go in.
        held = SimpleNamespace(id=s.execute(insert(Project.__table__).values(
            name="Migration 0041 project", kind="gpu").returning(Project.__table__.c.id))
            .scalar_one())

        def pay(**kw):
            row = {"partner_id": who.id, "project_id": held.id, "amount_usd": Decimal(1),
                   "kind": WithdrawalKind.SETTLEMENT, "occurred_on": date(2026, 12, 1), **kw}
            return s.execute(insert(pays).values(**row).returning(pays.c.id)).scalar_one()

        ids = {
            "month": pay(due_month=date(2026, 11, 1), month_due_usd=Decimal(1),
                         reference="month:x"),
            "everything": pay(reference="settle:abc"),
            "part": pay(due_month=date(2026, 11, 1), reference="month:y"),
            "withdrawal": pay(kind=WithdrawalKind.WITHDRAWAL),
            "voided": pay(due_month=date(2026, 11, 1), month_due_usd=Decimal(1),
                          voided_at=datetime.now(UTC), void_reason="x"),
        }
        # 0040 has no old_rule column yet, and the model would send its default.
        sale = s.execute(text(
            "INSERT INTO wallet_sales (sold_on, amount, currency, usd_amount, market_usd)"
            " VALUES ('2026-12-01', 1, 'USD', 1, 1) RETURNING id")).scalar_one()
        s.commit()
        try:
            command.upgrade(cfg, "0041")
            kept = dict(s.execute(select(pays.c.id, pays.c.month_prices)
                                  .where(pays.c.id.in_(ids.values()))).all())
            assert {k: kept[i] for k, i in ids.items()} == {
                "month": {"before": True}, "everything": {"before": True}, "part": None,
                "withdrawal": None, "voided": None}
            assert s.scalar(select(sales.c.old_rule).where(sales.c.id == sale)) is True
            s.commit()
        finally:
            s.rollback()
            s.execute(delete(pays).where(pays.c.id.in_(ids.values())))
            s.execute(delete(sales).where(sales.c.id == sale))
            s.execute(delete(Project).where(Project.id == held.id))
            s.execute(delete(Partner).where(Partner.id == who.id))
            s.commit()
            command.upgrade(cfg, "head")


def test_0042_going_back_names_the_days_that_keep_salad_money(db_url, migrated_engine, caplog):
    """The downgrade deletes the Salad records but not the computed days: it says which days to
    recompute, and says nothing when there was no Salad money."""
    from datetime import UTC, datetime

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0041")
    assert "Salad" not in caplog.text
    command.upgrade(cfg, "head")
    with migrated_engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO revenue_records (platform_id, source_record_id, stream, nature, source,"
            " period_start, period_end, currency, gross_amount, fee_amount, net_amount,"
            " usd_net_amount) SELECT id, 'salad:1:1:2026-10-02', 'rental', 'actual',"
            " 'manual_adjustment', :lo, :hi, 'USD', 4, 0, 4, 4 FROM platforms WHERE code='salad'"),
            {"lo": datetime(2026, 10, 2, 3, tzinfo=UTC), "hi": datetime(2026, 10, 3, tzinfo=UTC)})
    try:
        command.downgrade(cfg, "0041")
        assert "from 2026-10-02 to 2026-10-03" in caplog.text
        with migrated_engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM revenue_records")) == 0
    finally:
        command.upgrade(cfg, "head")


def test_0044_moves_the_lan_ip_onto_the_machine_and_ends_old_codes(db_url, migrated_engine):
    """An ASIC read from machines.list keeps being read: its LAN account's ip and kind land on the
    machine. A code that had run out stays dead now that codes have no end; a live one lives."""
    from datetime import UTC, datetime, timedelta

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0043")
    now = datetime.now(UTC)
    with migrated_engine.begin() as conn:
        def device(name, kind="asic", code=None, expires=None):
            return conn.scalar(text(
                "INSERT INTO devices (name, device_type, enroll_code_hash, enroll_expires_at)"
                " VALUES (:n, :k, :c, :e) RETURNING id"),
                {"n": name, "k": kind, "c": code, "e": expires})

        listed, odd = device("Mig miner 1"), device("Mig miner 2")
        old_code = device("Mig rig 1", "gpu_rig", "a" * 64, now - timedelta(hours=2))
        live_code = device("Mig rig 2", "gpu_rig", "b" * 64, now + timedelta(minutes=30))
        for dev, ip in ((listed, "192.168.1.14"), (odd, "not an ip")):
            acct = conn.scalar(text(
                "INSERT INTO integration_accounts (platform_id, label, config)"
                " SELECT id, :label, CAST(:config AS jsonb) FROM platforms WHERE code = 'lan'"
                " RETURNING id"),
                {"label": f"mig-{dev}", "config": f'{{"ip": "{ip}", "kind": "cgminer"}}'})
            conn.execute(text(
                "INSERT INTO device_platform_links (device_id, integration_account_id, role,"
                " external_id, active_from) VALUES (:d, :a, 'mining', :x, DATE '2026-01-01')"),
                {"d": dev, "a": acct, "x": f"mig-{dev}"})
    try:
        command.upgrade(cfg, "0044")
        with migrated_engine.connect() as conn:
            got = {r[0]: tuple(r[1:]) for r in conn.execute(text(
                "SELECT id, host(internal_ip), lan_kind, enroll_code_hash FROM devices"
                " WHERE name LIKE 'Mig %'")).all()}
        assert got[listed][:2] == ("192.168.1.14", "cgminer")
        assert got[odd][:2] == (None, None)
        assert got[old_code][2] is None and got[live_code][2] == "b" * 64
    finally:
        with migrated_engine.begin() as conn:
            conn.execute(text("DELETE FROM device_platform_links WHERE external_id LIKE 'mig-%'"))
            conn.execute(text("DELETE FROM integration_accounts WHERE label LIKE 'mig-%'"))
            conn.execute(text("DELETE FROM devices WHERE name LIKE 'Mig %'"))
        command.upgrade(cfg, "head")


def _seed_migration():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "migrations/versions/20261029_0002_seed_reference_data.py"
    spec = importlib.util.spec_from_file_location("seed_0002", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_new_install_timezone_follows_default_timezone(monkeypatch):
    """Anyone's install starts in their own timezone; without DEFAULT_TIMEZONE, UTC."""
    seed = _seed_migration()
    monkeypatch.setenv("DEFAULT_TIMEZONE", "America/New_York")
    assert seed.first_timezone() == "America/New_York"
    monkeypatch.delenv("DEFAULT_TIMEZONE")
    assert seed.first_timezone() == "UTC"
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Mars/Olympus")
    with pytest.raises(Exception):  # noqa: B017 - zoneinfo raises a few kinds
        seed.first_timezone()


def test_0045_turns_bhd_into_local_without_moving_a_number(db_url, migrated_engine):
    """The owner's panel upgrades with every amount and rate the same: 'BHD' becomes 'LOCAL' in
    every currency column and fx row, the currency setting is the Bahraini dinar, a saved
    invoice's figures take the new names; the downgrade gives all of it back."""
    import json

    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0044")
    with migrated_engine.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM fx_rates WHERE base = 'LOCAL'")) == 0
        partner = conn.scalar(text(
            "INSERT INTO partners (code, name) VALUES ('MIG45', 'Mig 45') RETURNING id"))
        proj = conn.scalar(text(
            "INSERT INTO projects (name, kind) VALUES ('Mig 45', 'gpu') RETURNING id"))
        rate = conn.scalar(text(
            "INSERT INTO fx_rates (base, quote, rate, as_of, source) VALUES ('BHD', 'USD',"
            " 2.659574468085106383, TIMESTAMPTZ '2026-11-05 00:00:00+00', 'mig45')"
            " RETURNING id"))
        price = conn.scalar(text(
            "INSERT INTO partner_electricity_prices (partner_id, effective_from, amount,"
            " currency) VALUES (:p, DATE '2026-11-01', 0.016, 'BHD') RETURNING id"),
            {"p": partner})
        bill = conn.scalar(text(
            "INSERT INTO electricity_bills (project_id, period_start, period_end, amount,"
            " currency, amount_usd) VALUES (:j, DATE '2026-11-01', DATE '2026-11-30', 12.345,"
            " 'BHD', 32.83244681) RETURNING id"), {"j": proj})
        sale = conn.scalar(text(
            "INSERT INTO wallet_sales (sold_on, amount, currency, usd_amount, market_usd)"
            " VALUES (DATE '2026-11-10', 2.256, 'BHD', 6, 6) RETURNING id"))
        conn.execute(text("UPDATE app_settings SET value = '\"BHD\"'::jsonb"
                          " WHERE key = 'display_currency'"))
        data = {"money": {"net_usd": "10", "net_bhd": "3.760", "fixed_fee_bhd": None},
                "paid": {"usd": "10", "bhd": "3.760"},
                "electricity": {"cost_bhd": "1.000", "bhd_usd": "2.65",
                                "tariff_bhd_per_kwh": "0.016"},
                "projects": [{"electricity_bhd": "1.000", "price": {"bhd_per_kwh": "0.016"}}],
                "bills": [{"currency": "BHD", "amount": "12.345"}]}
        inv = conn.scalar(text(
            "INSERT INTO partner_invoices (kind, partner_id, number, period_start, period_end,"
            " issued_on, data) VALUES ('gpu', :p, 'MIG-45', DATE '2026-11-01',"
            " DATE '2026-12-01', DATE '2026-12-01', CAST(:d AS jsonb)) RETURNING id"),
            {"p": partner, "d": json.dumps(data)})

    def stored():
        with migrated_engine.connect() as conn:
            return {
                "rate": conn.execute(text("SELECT base, rate FROM fx_rates WHERE id = :i"),
                                     {"i": rate}).one(),
                "price": conn.execute(text("SELECT currency, amount FROM"
                                           " partner_electricity_prices WHERE id = :i"),
                                      {"i": price}).one(),
                "bill": conn.execute(text("SELECT currency, amount, amount_usd FROM"
                                          " electricity_bills WHERE id = :i"), {"i": bill}).one(),
                "sale": conn.execute(text("SELECT currency, amount, usd_amount FROM wallet_sales"
                                          " WHERE id = :i"), {"i": sale}).one(),
                "display": conn.scalar(text("SELECT value FROM app_settings"
                                            " WHERE key = 'display_currency'")),
                "currency": conn.scalar(text("SELECT value FROM app_settings"
                                             " WHERE key = 'local_currency'")),
                "auto": conn.scalar(text("SELECT value FROM app_settings"
                                         " WHERE key = 'local_currency_auto_rate'")),
                "invoice": conn.scalar(text("SELECT data FROM partner_invoices WHERE id = :i"),
                                       {"i": inv}),
                "peg": conn.scalar(text("SELECT base FROM fx_rates"
                                        " WHERE source = 'manual:peg_0.376'")),
            }

    try:
        before = stored()
        command.upgrade(cfg, "0045")
        up = stored()
        assert up["rate"] == ("LOCAL", before["rate"][1])
        assert up["price"] == ("LOCAL", D("0.01600000"))
        assert up["bill"] == ("LOCAL", D("12.34500000"), D("32.83244681"))
        assert up["sale"] == ("LOCAL", D("2.25600000"), D("6.00000000"))
        assert up["display"] == "LOCAL" and up["peg"] == "LOCAL"
        assert up["currency"]["code"] == "BHD" and up["currency"]["decimals"] == 3
        assert up["currency"]["symbol_ar"] == "د.ب" and up["currency"]["subunit_en"] == "fils"
        assert up["auto"] is False
        assert up["invoice"] == {
            "money": {"net_usd": "10", "net_local": "3.760", "fixed_fee_local": None},
            "paid": {"usd": "10", "local": "3.760"},
            "electricity": {"cost_local": "1.000", "local_usd": "2.65",
                            "tariff_local_per_kwh": "0.016"},
            "projects": [{"electricity_local": "1.000", "price": {"local_per_kwh": "0.016"}}],
            "bills": [{"currency": "LOCAL", "amount": "12.345"}]}
        with migrated_engine.connect() as conn:
            for table in ("partner_electricity_prices", "electricity_bills"):
                with pytest.raises(Exception):  # noqa: B017 - the CHECK refuses BHD now
                    with conn.begin():
                        conn.execute(text(f"UPDATE {table} SET currency = 'BHD'"))  # noqa: S608
        command.downgrade(cfg, "0044")
        assert stored() | {"currency": None, "auto": None} == before | {
            "currency": None, "auto": None}
        with migrated_engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM app_settings"
                                    " WHERE key LIKE 'local_currency%'")) == 0
            assert conn.scalar(text("SELECT count(*) FROM fx_rates WHERE base = 'LOCAL'")) == 0
    finally:
        with migrated_engine.begin() as conn:
            conn.execute(text("DELETE FROM partner_invoices WHERE number = 'MIG-45'"))
            conn.execute(text("DELETE FROM wallet_sales WHERE id = :i"), {"i": sale})
            conn.execute(text("DELETE FROM electricity_bills WHERE id = :i"), {"i": bill})
            conn.execute(text("DELETE FROM partner_electricity_prices WHERE id = :i"),
                         {"i": price})
            conn.execute(text("DELETE FROM fx_rates WHERE id = :i"), {"i": rate})
            conn.execute(text("DELETE FROM projects WHERE name = 'Mig 45'"))
            conn.execute(text("DELETE FROM partners WHERE code = 'MIG45'"))
            conn.execute(text("UPDATE app_settings SET value = '\"USD\"'::jsonb"
                              " WHERE key = 'display_currency'"))
        command.upgrade(cfg, "head")


class TestNewInstallCurrency:
    """0045 on an empty database (a new install): the env's currency without the dinar's peg, or
    US dollars only; a panel already holding dinars keeps them and the peg (test above)."""

    def _upgrade_empty(self, db_url, migrated_engine, monkeypatch, code):
        from app.core.config import get_settings

        cfg = alembic_config(db_url)
        command.downgrade(cfg, "0044")
        if code is None:
            monkeypatch.delenv("LOCAL_CURRENCY", raising=False)
        else:
            monkeypatch.setenv("LOCAL_CURRENCY", code)
        get_settings.cache_clear()
        try:
            command.upgrade(cfg, "0045")
            with migrated_engine.connect() as conn:
                return (conn.scalar(text("SELECT value FROM app_settings"
                                         " WHERE key = 'local_currency'")),
                        conn.execute(text("SELECT rate, source FROM fx_rates"
                                          " WHERE base = 'LOCAL'")).all())
        finally:
            command.downgrade(cfg, "0044")
            monkeypatch.undo()
            get_settings.cache_clear()
            command.upgrade(cfg, "head")

    def test_an_env_currency_gets_no_dinar_peg(self, db_url, migrated_engine, monkeypatch):
        currency, rates = self._upgrade_empty(db_url, migrated_engine, monkeypatch, "EUR")
        assert currency["code"] == "EUR" and currency["decimals"] == 2
        assert rates == []  # a 100 EUR bill must not be read as 265.96 USD

    def test_no_env_currency_is_dollars_only(self, db_url, migrated_engine, monkeypatch):
        currency, rates = self._upgrade_empty(db_url, migrated_engine, monkeypatch, None)
        assert currency["code"] == "USD" and rates == []

    def test_dinars_from_the_env_keep_their_peg(self, db_url, migrated_engine, monkeypatch):
        currency, rates = self._upgrade_empty(db_url, migrated_engine, monkeypatch, "BHD")
        assert currency["code"] == "BHD" and currency["subunit_en"] == "fils"
        assert [s for _r, s in rates] == ["manual:peg_0.376"]

    def test_back_on_the_test_install(self, db):
        """The session database is the dinar install again after the tests above."""
        assert db.scalars(select(FxRate).where(FxRate.base == "LOCAL")).one().source == (
            "manual:peg_0.376")
