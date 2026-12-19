"""Round 7 accounting fixes: entries far back reach the books, expenses on a machine that isn't in
service that day are still charged, carry_forward keeps the equal-electricity rule, a split-off
card pays no computer overhead, a zero-net record keeps its rate."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, func, select

from app.core import money
from app.models import (
    AppSetting,
    DailyDevicePnl,
    FxRate,
    PartnerAllocation,
    TelemetryReading,
)
from app.models.common import (
    DistributionNature,
    ExpenseAllocation,
    ExpenseCategory,
    RevenueStream,
    TelemetrySource,
)
from app.services import (
    accounting,
    catalog,
    distribution,
    invoice,
    invoice_pdf,
    local_currency,
    partner_period,
    project,
)
from app.services import devices as device_service
from tests.test_accounting import CTX, DAY, NOW, device, local, rental, revenue
from tests.test_partner_price import DAY1, day_of, today_is, world

pytestmark = pytest.mark.integration

TODAY = date(2026, 12, 19)
OLD = TODAY - timedelta(days=120)


def _row(db, rig, day):
    return db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == rig.id,
                                                   DailyDevicePnl.day == day)).one()


def _charged(db, day):
    pnl = db.scalar(select(func.coalesce(func.sum(DailyDevicePnl.other_expenses), 0))
                    .where(DailyDevicePnl.day == day))
    alloc = db.scalar(select(func.coalesce(func.sum(PartnerAllocation.expenses_usd), 0)).where(
        PartnerAllocation.day == day, PartnerAllocation.nature == DistributionNature.REALIZED))
    return pnl, alloc


class TestRefreshFromAnyDay:
    """ACC-01: an entry dated long ago is recomputed, not left out of the books."""

    def test_an_old_expense_is_charged(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        today_is(monkeypatch, TODAY)
        distribution.recompute_range(db, CTX, OLD, OLD)
        assert _row(db, rig, OLD).other_expenses == 0
        row = catalog.create_expense(db, CTX, incurred_on=OLD, category=ExpenseCategory.OTHER,
                                     description="old repair", amount_usd=D(50),
                                     allocation=ExpenseAllocation.EQUAL_PER_DEVICE)
        distribution.refresh_from(db, CTX, row.incurred_on)
        db.expire_all()
        assert _row(db, rig, OLD).other_expenses == D(50)
        assert _charged(db, OLD) == (D(50), D(50))

    def test_an_old_tariff_is_applied(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        today_is(monkeypatch, TODAY)
        start = accounting.make_day_context(db, OLD).start
        db.add_all(TelemetryReading(device_id=rig.id, gpu_index=-1, power_w=1000,
                                    measured_at=start + i * timedelta(minutes=1),
                                    source=TelemetrySource.AGENT) for i in range(60))
        db.flush()
        distribution.recompute_range(db, CTX, OLD, OLD)
        assert _row(db, rig, OLD).electricity_cost == 0
        t = catalog.create_tariff(db, CTX, effective_from=OLD, usd_per_kwh=D("0.10"))
        distribution.refresh_from(db, CTX, t.effective_from)
        db.expire_all()
        assert _row(db, rig, OLD).electricity_cost == D("0.1")  # 1 kWh at $0.10

    def test_a_cap_passed_by_an_older_caller_is_ignored(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        today_is(monkeypatch, TODAY)
        distribution.refresh_from(db, CTX, OLD, 3)
        assert _row(db, rig, OLD) is not None

    def test_a_future_day_recomputes_only_today(self, db, monkeypatch):
        today_is(monkeypatch, TODAY)
        _p, rig, _ids = world(db)
        db.execute(delete(DailyDevicePnl))
        distribution.refresh_from(db, CTX, TODAY + timedelta(days=5))
        days = set(db.scalars(select(DailyDevicePnl.day).where(
            DailyDevicePnl.device_id == rig.id)))
        assert days == {TODAY}


class TestExpenseOnMachineOutOfService:
    """ACC-03: an expense on a machine that isn't computed that day still reaches its owners."""

    def test_custom_split_naming_an_archived_machine_charges_all_of_it(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        old = device(db, "Old rig")
        device_service.archive_device(db, CTX, old, "sold")
        old.archived_at = datetime(2026, 12, 1, tzinfo=UTC)
        db.flush()
        today_is(monkeypatch, TODAY)
        day = TODAY - timedelta(days=2)
        row = catalog.create_expense(db, CTX, incurred_on=day, category=ExpenseCategory.RENT,
                                     description="rent", amount_usd=D(100),
                                     allocation=ExpenseAllocation.CUSTOM,
                                     allocation_detail={"device_weights": {str(rig.id): 1,
                                                                           str(old.id): 1}})
        distribution.refresh_from(db, CTX, row.incurred_on)
        db.expire_all()
        assert _charged(db, day)[0] == D(100)
        assert _row(db, old, day).other_expenses == D(50)

    def test_device_only_expense_after_archive_reaches_its_partners(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        today_is(monkeypatch, TODAY)
        day = TODAY - timedelta(days=1)
        device_service.archive_device(db, CTX, rig, "sold")
        rig.archived_at = datetime(2026, 12, 10, tzinfo=UTC)
        db.flush()
        row = catalog.create_expense(db, CTX, incurred_on=day,
                                     category=ExpenseCategory.MAINTENANCE,
                                     description="shipping it to the buyer", amount_usd=D(40),
                                     allocation=ExpenseAllocation.DEVICE_ONLY, device_id=rig.id)
        distribution.refresh_from(db, CTX, row.incurred_on)
        db.expire_all()
        assert _charged(db, day) == (D(40), D(40))

    def test_an_out_of_service_machine_takes_no_part_of_an_equal_split(self, db, monkeypatch):
        _p, rig, _ids = world(db)
        old = device(db, "Old rig")
        device_service.archive_device(db, CTX, old, "sold")
        old.archived_at = datetime(2026, 12, 1, tzinfo=UTC)
        db.flush()
        today_is(monkeypatch, TODAY)
        day = TODAY - timedelta(days=2)
        catalog.create_expense(db, CTX, incurred_on=day, category=ExpenseCategory.RENT,
                               description="a", amount_usd=D(30),
                               allocation=ExpenseAllocation.DEVICE_ONLY, device_id=old.id)
        catalog.create_expense(db, CTX, incurred_on=day, category=ExpenseCategory.RENT,
                               description="b", amount_usd=D(20),
                               allocation=ExpenseAllocation.EQUAL_PER_DEVICE)
        distribution.refresh_from(db, CTX, day)
        db.expire_all()
        assert _row(db, rig, day).other_expenses == D(20)
        assert _row(db, old, day).other_expenses == D(30)


class TestCarryForward:
    """ACC-05: under carry_forward each row still adds up and electricity stays equal."""

    @pytest.mark.parametrize("policy", ["allocate", "carry_forward"])
    def test_row_adds_up_on_a_profitable_day(self, db, policy):
        _p, _rig, _ids = world(db)  # A : B = 3 : 1, $10 mining, $8 electricity
        day_of(db, _rig, DAY1, policy)
        rows = list(db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == DAY1,
            PartnerAllocation.nature == DistributionNature.REALIZED)))
        assert rows
        for a in rows:
            assert a.net_usd == a.revenue_usd - a.fees_usd - a.electricity_usd - a.expenses_usd

    def test_a_loss_is_held_back_then_recovered(self, db):
        _p, rig, ids = world(db)
        day0, day1 = DAY1 - timedelta(days=1), DAY1
        day_of(db, rig, day0, "carry_forward", mining="0", elec="4", kwh="40")  # a $4 loss
        loss_day = {a.partner_id: a.net_usd for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == day0,
            PartnerAllocation.nature == DistributionNature.REALIZED))}
        assert loss_day == {ids["A"]: D(0), ids["B"]: D(0)}  # nothing distributed on a loss
        day_of(db, rig, day1, "carry_forward")  # $10 - $8 = $2, all of it goes to the old loss
        net = {a.partner_id: a.net_usd for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == day1,
            PartnerAllocation.nature == DistributionNature.REALIZED))}
        assert sum(net.values()) == D(0)


class TestCardMachineOverhead:
    """ACC-06: a card split off into its own machine pays no computer overhead when estimated."""

    def test_card_machine_estimate_has_no_overhead(self, db):
        host = device(db, "PC", cards=1)
        card = device(db, "PC card 2", cards=1, host_device_id=host.id)
        db.add(AppSetting(key="system_overhead_watts", value=100,
                          effective_from=local(0) - timedelta(days=30)))
        db.add_all(TelemetryReading(device_id=card.id, gpu_index=0, source=TelemetrySource.AGENT,
                                    measured_at=local(0) - timedelta(days=1)
                                    + timedelta(minutes=i), power_w=D(200)) for i in range(30))
        db.flush()
        rental(db, card, local(0), local(10))  # rented 10 h, no reading that day
        rows = {r.device_id: r for r in accounting.compute_day(db, DAY, NOW)}
        assert rows[card.id].energy_kwh_estimated == D("2.0000")  # 200 W x 10 h


class TestZeroNetRecord:
    """ACC-11: a local-currency record whose fee is all of it is valued at its own rate."""

    def test_zero_net_local_record_uses_its_rate(self, db):
        dev = device(db)
        fx = FxRate(base="LOCAL", quote="USD", rate=D("2.5"), source="test",
                    as_of=datetime(2026, 1, 1, tzinfo=UTC))
        db.add(fx)
        db.flush()
        revenue(db, dev, stream=RevenueStream.RENTAL, gross="10", fee="10", currency="LOCAL",
                usd_net_amount=D(0), fx_rate_id=fx.id)
        row = accounting.compute_day(db, DAY, NOW)[0]
        assert row.rental_revenue_actual == D(25)
        assert row.fees == D(25)


class TestPeriodRate:
    """ACC-04: a period's local figures are at the rate in force at its end, and a paid invoice
    keeps the rate it was made at."""

    @staticmethod
    def _rate(db, value, when):
        db.add(FxRate(base="LOCAL", quote="USD", rate=D(value), source="test", as_of=when))
        db.flush()

    def _setup(self, db, monkeypatch):
        from tests.test_accounting import tariff
        from tests.test_partner_period import NOV1, worked_day
        from tests.test_partner_price import priced

        local_currency.set_currency(db, CTX, {"code": "BHD", "decimals": 3,
                                              "name_en": "Bahraini dinars", "name_ar": "دينار",
                                              "symbol_en": "BD", "symbol_ar": "د.ب"})
        _p, rig, ids = world(db)
        tariff(db, "0.10")
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        self._rate(db, "2.65", datetime(2026, 10, 1, tzinfo=UTC))
        priced(db, monkeypatch, ids["A"], "0.010", "LOCAL", on=NOV1)  # 0.010 local per kWh
        worked_day(db, rig, NOV1, rental_h="24", kwh="80")  # A pays half: 40 kWh
        today_is(monkeypatch, date(2026, 12, 3))
        return ids, NOV1

    def test_a_past_period_is_at_the_rate_of_its_end(self, db, monkeypatch):
        ids, nov1 = self._setup(db, monkeypatch)
        first = invoice.build(db, "gpu", ids["A"], nov1, date(2026, 12, 1))
        assert D(first["electricity"]["cost_local"]) == D("0.400")  # 40 kWh x 0.010
        self._rate(db, "2.00", datetime(2026, 12, 2, tzinfo=UTC))  # the rate moves later
        again = invoice.build(db, "gpu", ids["A"], nov1, date(2026, 12, 1))
        assert again["electricity"]["cost_local"] == first["electricity"]["cost_local"]
        assert again["money"]["net_local"] == first["money"]["net_local"]

    def test_a_final_invoice_keeps_its_rate(self, db, monkeypatch):
        ids, nov1 = self._setup(db, monkeypatch)
        row = invoice.save(db, CTX, "gpu", ids["A"], nov1, date(2026, 12, 1))
        row.data = {**row.data, "final": True, "status": "paid"}
        kept = row.data["electricity"]["local_usd"]
        # a rate stored later for a moment inside the month (a correction typed afterwards)
        self._rate(db, "2.00", datetime(2026, 11, 15, tzinfo=UTC))
        view = invoice.view(db, row)
        assert view["electricity"]["local_usd"] == kept
        assert row.data["electricity"]["local_usd"] == kept

    def test_a_local_tariff_shows_as_entered(self, db, monkeypatch):
        from app.models import ElectricityTariff

        ids, nov1 = self._setup(db, monkeypatch)
        db.add(ElectricityTariff(effective_from=nov1, usd_per_kwh=D("0.0821"),
                                 amount=D("0.031"), currency="LOCAL"))
        db.flush()
        # a kept rate that isn't the tariff day's own: the price entered still reads as entered
        got = partner_period.partner_period(db, "gpu", ids["B"], nov1, date(2026, 12, 1),
                                            rate=D("2.00"))
        assert got["electricity"]["tariff_local_per_kwh"] == D("0.031")


class TestChangeoverDay:
    """SIM-03: when the timezone or day start changes, the first day under the new setting starts
    where the last one under the old ended: no hours lost or counted twice."""

    def test_the_day_after_a_change_starts_where_the_old_one_ended(self, db):
        from app.models import AppSetting as Setting
        from app.services import settings as cfg_service

        assert cfg_service.accounting_config(db, NOW).timezone == "Asia/Bahrain"  # the seed's
        db.add(Setting(key="timezone", value="UTC",
                       effective_from=datetime(2026, 12, 10, tzinfo=UTC)))
        db.flush()
        before = accounting.make_day_context(db, date(2026, 12, 9))
        after = accounting.make_day_context(db, date(2026, 12, 10))
        assert after.start == before.end
        later = accounting.make_day_context(db, date(2026, 12, 11))
        assert later.start == after.end


class TestActiveDays:
    """ACC-08: active days over all a partner's projects is the days any of them worked."""

    def test_active_days_is_a_union(self, db, monkeypatch):
        from tests.test_partner_period import NOV1, NOV2, worked_day

        _p, rig, ids = world(db)
        rig2 = device(db, "Rig 2")
        project.save_project(db, CTX, None, "Q", [{"name": "A", "amount_usd": "100"}],
                             [rig2.id], [])
        today_is(monkeypatch, NOV2 + timedelta(days=5))
        worked_day(db, rig, NOV1, rental_h="24")
        worked_day(db, rig, NOV2, rental_h="0", mining_h="0", rental="0", mining="0")
        worked_day(db, rig2, NOV1, rental_h="0", mining_h="0", rental="0", mining="0")
        worked_day(db, rig2, NOV2, mining_h="24")
        work = partner_period.partner_period(db, "gpu", ids["A"], NOV1, NOV2)["work"]
        assert work["active_days"] == 2


class TestCents:
    """ACC-09: every cents figure is rounded half-up through one helper."""

    def test_one_helper_half_up(self):
        assert money.cents(D("2.345")) == D("2.35")
        assert money.cents(D("-2.345")) == D("-2.35")
        assert money.cents("2.344999") == D("2.34")

    def test_invoice_and_pdf_agree(self):
        assert invoice._cents(D("2.345")) == D("2.35")  # noqa: SLF001
        assert invoice_pdf.usd(D("2.345")) == "$2.35"
        assert invoice_pdf.usd(D("2.335")) == "$2.34"


class TestInvoiceReadsWriteNothing:
    """SEC-13: the GET invoice routes work a live invoice out in memory; nothing is stored."""

    def test_get_list_one_and_pdf_leave_the_row_alone(self, api, monkeypatch):
        from app.models import PartnerInvoice
        from app.models.common import Role
        from tests.test_auth_api import logged_in
        from tests.test_partner_period import LATER, NOV1, worked_day

        with api.session() as s:
            _p, rig, ids = world(s)
            today_is(monkeypatch, LATER)
            worked_day(s, rig, NOV1, rental_h="12")
            row = invoice.save(s, CTX, "gpu", ids["A"], NOV1, date(2026, 12, 1))
            row.data = {**row.data, "updated_at": "stale"}
            s.commit()
            invoice_id = row.id
        logged_in(api, "v", Role.VIEWER)
        listed = api.client.get("/api/invoices", params={"kind": "gpu", "partner_id": ids["A"]})
        one = api.client.get(f"/api/invoices/{invoice_id}")
        pdf = api.client.get(f"/api/invoices/{invoice_id}/pdf", params={"lang": "en"})
        assert listed.status_code == one.status_code == pdf.status_code == 200
        assert one.json()["data"]["updated_at"] != "stale"  # shown up to date
        with api.session() as s:
            assert s.get(PartnerInvoice, invoice_id).data["updated_at"] == "stale"


def _invoice(db, monkeypatch, name="A"):
    from app.models import Partner
    from tests.test_partner_period import LATER, NOV1, worked_day

    _p, rig, ids = world(db)
    db.get(Partner, ids["A"]).name = name
    today_is(monkeypatch, LATER)
    worked_day(db, rig, NOV1, rental_h="12")
    return invoice.build(db, "gpu", ids["A"], NOV1, date(2026, 12, 1))


def _words(monkeypatch, inv, lang):
    seen: list[str] = []
    real = invoice_pdf._Doc.text  # noqa: SLF001

    def spy(self, x, y, w, h, s, align="S"):
        seen.append(s)
        return real(self, x, y, w, h, s, align)

    monkeypatch.setattr(invoice_pdf._Doc, "text", spy)  # noqa: SLF001
    invoice_pdf.render(inv, lang)
    return seen


class TestInvoicePdfWords:
    """G14: the English PDF says kWh. SIM-14: an ASIC invoice speaks of machines, and income
    without readings shows "no readings", not "stopped 100%"."""

    def test_english_says_kwh(self, db, monkeypatch):
        inv = _invoice(db, monkeypatch)
        en = " ".join(_words(monkeypatch, inv, "en"))
        assert "kWh" in en and "KWH" not in en
        assert "KWH" in " ".join(_words(monkeypatch, inv, "ar"))  # the Arabic choice

    def test_asic_notes_speak_of_machines(self, db, monkeypatch):
        inv = {**_invoice(db, monkeypatch), "kind": "asic"}
        en = " ".join(_words(monkeypatch, inv, "en"))
        assert "card" not in en.lower()
        assert "machine" in en

    def test_income_without_readings_is_not_stopped(self, db, monkeypatch):
        inv = _invoice(db, monkeypatch)
        work = {**inv["work"], "rental_days": "0", "mining_days": "0", "worked_days": "0",
                "idle_days": inv["work"]["elapsed_days"], "rental_pct": "0.0",
                "mining_pct": "0.0", "idle_pct": "100.0", "active_days": 0}
        words = _words(monkeypatch, {**inv, "work": work}, "en")
        assert "No readings" in words
        assert "Stopped" not in words


class TestPdfFonts:
    """SIM-13 / G20: a name in a script the Arabic font lacks (Chinese) still prints."""

    def test_a_chinese_name_finds_a_font(self, db, monkeypatch, caplog):
        from app.services import exports

        if not any(path for path, _n in exports.script_fallbacks()):
            pytest.skip("no CJK-capable font on this machine")
        inv = _invoice(db, monkeypatch, "王伟")
        caplog.set_level("WARNING", logger="fpdf")
        invoice_pdf.render(inv, "en")
        assert not [r for r in caplog.records if "王" in r.getMessage()]


class TestCsvExport:
    """SEC-11: no cell of a CSV export starts like a formula. SIM-10: the rental column is
    Clore and Salad."""

    def test_formula_like_cells_are_quoted(self):
        from app.services import exports

        report = {"partners": [{"id": 1, "code": "-1", "name": "+cmd|' /C calc'!A0"},
                               {"id": 2, "code": "P2", "name": "@SUM(A1)"}],
                  "rows": [], "totals": {"partners": {}, **{c: D(0) for c in
                                                             exports.COLUMNS[1:]}}}
        text = exports.to_csv(report, "en").decode("utf-8-sig")
        header = next(csv.reader(io.StringIO(text)))
        for cell in header:
            assert not cell.startswith(("=", "+", "-", "@", "\t", "\r")), cell
        assert "'-1 +cmd|' /C calc'!A0" in header
        assert exports.safe_cell("-12.5") == "-12.5"  # a negative number stays a number

    def test_rental_column_names_clore_and_salad(self):
        from app.services import exports

        assert exports.HEADERS["en"]["rental_revenue_actual"].startswith(
            "Rental revenue (Clore + Salad")
        assert "Salad" in exports.HEADERS["ar"]["rental_revenue_actual"]


class TestImageSize:
    """SEC-16: a picture over about 25 MP is refused before it is decoded."""

    def test_max_pixels(self):
        from app.services import invoice_notes

        assert invoice_notes.MAX_PIXELS <= 25_000_000


def _yen(db):
    local_currency.set_currency(db, CTX, {"code": "JPY", "decimals": 0, "name_en": "Yen",
                                          "name_ar": "ين", "symbol_en": "JPY", "symbol_ar": "ين"})


class TestLocalAmounts:
    """ACC-10: a bill in the local currency keeps to its decimals. G15: a refusal names the
    real currency, not the LOCAL token. U-1: a coin sale on a past day is at that day's rate."""

    def test_bill_amount_respects_currency_decimals(self, db, monkeypatch):
        from app.services import electricity_bill

        p, _rig, ids = world(db)
        _yen(db)
        local_currency.set_rate(db, CTX, "0.0067")
        today_is(monkeypatch, date(2026, 12, 19))
        with pytest.raises(electricity_bill.BillError, match="0 decimal"):
            electricity_bill.preview(db, p, date(2026, 11, 1), date(2026, 11, 30),
                                     D("1234.5"), "LOCAL", [ids["A"], ids["B"]])
        ok = electricity_bill.preview(db, p, date(2026, 11, 1), date(2026, 11, 30), D("1234"),
                                      "LOCAL", [ids["A"], ids["B"]])
        assert ok is not None

    def test_no_rate_names_the_currency(self, db):
        from app.services import wallet_sales

        _yen(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        db.flush()
        with pytest.raises(wallet_sales.SaleError) as err:
            wallet_sales._usd(db, D("1000"), "LOCAL")  # noqa: SLF001
        assert "JPY" in str(err.value) and "LOCAL" not in str(err.value)

    def test_a_past_sale_is_at_that_days_rate(self, db):
        from app.services import wallet_sales

        _yen(db)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        db.add(FxRate(base="LOCAL", quote="USD", rate=D("0.01"), source="test",
                      as_of=datetime(2026, 11, 1, tzinfo=UTC)))
        db.add(FxRate(base="LOCAL", quote="USD", rate=D("0.02"), source="test",
                      as_of=datetime(2026, 12, 10, tzinfo=UTC)))
        db.flush()
        assert wallet_sales._usd(db, D("1000"), "LOCAL", date(2026, 11, 20)) == D(10)  # noqa: SLF001
        assert wallet_sales._usd(db, D("1000"), "LOCAL") == D(20)  # noqa: SLF001


class TestPaidAsOf:
    """U-2: a payment naming no project is spread by what each project had earned by `as_of`,
    not by what it earned later."""

    def test_unnamed_payment_spread_as_of(self, db, monkeypatch):
        from app.models.common import WithdrawalKind
        from tests.test_partner_period import NOV1, worked_day

        p, rig, ids = world(db)
        rig2 = device(db, "Rig 2")
        q = project.save_project(db, CTX, None, "Q", [{"name": "A", "amount_usd": "100"}],
                                 [rig2.id], [])
        today_is(monkeypatch, NOV1 + timedelta(days=20))
        worked_day(db, rig, NOV1, rental="8", mining="0", kwh="0")  # A: 3/4 of 8 = 6 on P
        worked_day(db, rig2, NOV1, rental="0", mining="0", kwh="0")
        later = NOV1 + timedelta(days=10)
        worked_day(db, rig, later, rental="40", mining="0", kwh="0")  # A earns 30 more on P
        distribution.record_transaction(db, CTX, partner_id=ids["A"],
                                        kind=WithdrawalKind.WITHDRAWAL, amount_usd=D(10),
                                        occurred_on=NOV1 + timedelta(days=1))
        then = distribution.paid_by_project(db, NOV1 + timedelta(days=1))[ids["A"]]
        assert then == {p.id: D(6), q.id: D(4)}


class TestSplitCardHistory:
    """SIM-09: a card split off into its own machine leaves a row on its old machine that never
    covered a day; the old machine's days from before its cards were seen are not given to it."""

    def test_days_before_the_cards_go_to_the_card_that_stayed(self, db):
        from app.models import DeviceGpu
        from app.services import home
        from tests.test_home import pnl

        seen = date(2026, 12, 10)
        rig = device(db, "Rig")
        stays = DeviceGpu(device_id=rig.id, slot=0, uuid="GPU-aaaa", installed_on=seen)
        left = DeviceGpu(device_id=rig.id, slot=1, uuid="GPU-bbbb", installed_on=seen,
                         removed_on=seen)  # split off on the day it was first seen
        own = device(db, "1x 3070", commissioned_on=seen, host_device_id=rig.id)
        db.add_all([stays, left, DeviceGpu(device_id=own.id, slot=1, uuid="GPU-bbbb",
                                           installed_on=seen)])
        db.flush()
        pnl(db, rig, seen - timedelta(days=5), rental="10")
        items = {i["key"]: i for i in home.all_time(
            db, "gpu", datetime(2026, 12, 19, 12, tzinfo=UTC))["items"]}
        assert items["card:GPU-aaaa"]["net"] == D(10)
        assert "card:GPU-bbbb" not in items or items["card:GPU-bbbb"]["net"] == 0


class TestNoHashrateEstimateSource:
    """COPY-16: the removed hashrate estimate sends no "where it came from" any more."""

    def test_view_has_no_estimate_source(self, db):
        from app.services import home

        world(db)
        view = home.view(db, "gpu", 7, datetime(2026, 12, 19, 12, tzinfo=UTC))
        assert "machine_per_day_estimate_source" not in view


class TestRecomputeNoFuture:
    """SIM-08: the daily engine refuses days that haven't come yet."""

    def test_a_future_range_is_refused(self, api, monkeypatch):
        from app.models.common import Role
        from tests.test_auth_api import logged_in

        today_is(monkeypatch, TODAY)
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        headers = {"X-CSRF-Token": csrf}
        r = api.client.post("/api/accounting/recompute", headers=headers,
                            json={"from": "2026-12-19", "to": "2026-12-20"})
        assert r.status_code == 422 and r.json()["detail"] == "range_in_future"
        ok = api.client.post("/api/accounting/recompute", headers=headers,
                             json={"from": "2026-12-18", "to": "2026-12-19"})
        assert ok.status_code == 200, ok.text
