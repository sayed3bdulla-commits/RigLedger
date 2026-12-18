"""Reports (GPU.md §10, §18 #11 thirty days, #12 all days without loss) and exports."""

import csv
import io
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import DailyDevicePnl, Device, Expense, Platform, RevenueRecord
from app.models.common import (
    AssetKind,
    DeviceType,
    ExpenseAllocation,
    ExpenseCategory,
    OwnershipMethod,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    Role,
)
from app.services import distribution, electricity, exports, ownership, reports
from tests.test_accounting import CTX, DAY, NOW, device, device_asset, local, partners, revenue
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration


def scenario(db):
    """Two partners own Rig-1 50/50; three days of data, one day left uncomputed."""
    p1, p2 = partners(db, 2)
    dev = device(db)
    device_asset(db, dev, {p1: "50", p2: "50"})
    revenue(db, dev, gross="10", fee="1")  # Oct 1, recognised mining
    revenue(db, dev, source=RevenueSource.WALLET_PAYOUT, gross="9")  # same money, paid
    revenue(
        db,
        dev,
        stream=RevenueStream.RENTAL,
        source=RevenueSource.CSV_IMPORT,
        gross="6",
        start=local(0, 2),
        end=local(24, 2),
    )
    revenue(
        db,
        dev,
        nature=RevenueNature.ESTIMATE,
        source=RevenueSource.HASHRATE_ESTIMATE,
        gross="4",
        start=local(0, 2),
        end=local(24, 2),
    )
    distribution.recompute_range(db, CTX, DAY, date(2026, 10, 2), NOW)
    return p1, p2, dev


class TestDailyReport:
    def test_every_day_present_and_uncomputed_days_flagged(self, db):
        scenario(db)
        rep = reports.daily_rows(db, DAY, date(2026, 10, 3))
        assert [r["day"] for r in rep["rows"]] == [DAY, date(2026, 10, 2), date(2026, 10, 3)]
        assert [r["computed"] for r in rep["rows"]] == [True, True, False]
        assert rep["days_not_computed"] == 1

    def test_columns_keep_actual_payouts_and_estimates_apart(self, db):
        p1, p2, _ = scenario(db)
        r1, r2, _ = reports.daily_rows(db, DAY, date(2026, 10, 3))["rows"]
        assert (r1["mining_revenue_actual"], r1["fees"], r1["mining_payouts_received"]) == (
            10,
            1,
            9,
        )
        assert r1["net_profit_actual"] == 9  # payouts NOT added on top
        assert r2["rental_revenue_actual"] == 6 and r2["revenue_estimate"] == 4
        assert r2["mining_revenue_unconfirmed"] == 4  # counted, and kept in its own column
        assert r2["net_profit_actual"] == 10 and r2["net_profit_estimate"] == 4
        assert r1["partners"] == {p1.id: D("4.5"), p2.id: D("4.5")}

    def test_totals_and_partner_totals(self, db):
        p1, p2, _ = scenario(db)
        rep = reports.daily_rows(db, DAY, date(2026, 10, 3))
        assert rep["totals"]["net_profit_actual"] == 19
        assert rep["totals"]["partners"] == {p1.id: D("9.5"), p2.id: D("9.5")}
        assert sum(rep["totals"]["partners"].values()) == rep["totals"]["net_profit_actual"]

    def test_device_filter_and_shared_pool_expense(self, db):
        _, _, dev = scenario(db)
        other = device(db, "Other")
        db.add(
            Expense(
                incurred_on=DAY,
                category=ExpenseCategory.INTERNET,
                description="isp",
                amount_usd=D(2),
                allocation=ExpenseAllocation.DEVICE_ONLY,
                device_id=other.id,
            )
        )
        db.flush()
        distribution.recompute_range(db, CTX, DAY, DAY, NOW)
        all_devices = reports.daily_rows(db, DAY, DAY)["rows"][0]
        only_rig = reports.daily_rows(db, DAY, DAY, dev.id)["rows"][0]
        assert all_devices["other_expenses"] == 2 and all_devices["devices"] == 2
        assert only_rig["other_expenses"] == 0 and only_rig["devices"] == 1

    def test_monthly_rollup(self, db):
        scenario(db)
        rep = reports.daily_rows(db, date(2026, 9, 29), date(2026, 10, 3))
        months = reports.monthly_rows(rep)
        assert [m["month"] for m in months] == ["2026-09", "2026-10"]
        assert months[0]["days"] == 2 and months[0]["days_not_computed"] == 2
        assert months[1]["net_profit_actual"] == 19

    def test_monthly_change_against_previous_month(self, db):
        scenario(db)
        revenue(db, device(db, "Rig-Nov"), gross="25", start=local(24 * 31), end=local(24 * 32))
        distribution.recompute_range(db, CTX, date(2026, 11, 1), date(2026, 11, 1), NOW)
        rep = reports.daily_rows(db, date(2026, 9, 30), date(2026, 11, 1))
        sep, oct_, nov = reports.monthly_rows(rep)
        # a first month, or one after a month with no results at all, has nothing to compare with
        assert (sep["previous_net"], sep["change"], sep["change_pct"]) == (None, None, None)
        assert (oct_["previous_net"], oct_["change"], oct_["change_pct"]) == (None, None, None)
        assert nov["net_profit_actual"] == 25 and nov["previous_net"] == 19
        assert nov["change"] == 6 and nov["change_pct"] == D("31.6")
        # the months are the daily rows added up
        for m in (sep, oct_, nov):
            days = [r for r in rep["rows"] if r["day"].strftime("%Y-%m") == m["month"]]
            for k in ("rental_revenue_actual", "mining_revenue_actual", "electricity_cost",
                      "other_expenses", "net_profit_actual"):
                assert m[k] == sum((r[k] for r in days), D(0))
        assert sum((m["net_profit_actual"] for m in (sep, oct_, nov)), D(0)) == rep["totals"][
            "net_profit_actual"]

    def test_monthly_change_after_a_loss_and_from_zero(self):
        def month(key, net):
            return {"day": date.fromisoformat(f"{key}-01"), "computed": True, "partners": {},
                    **{k: D(0) for k in reports.MONEY_COLUMNS + reports.QUANTITY_COLUMNS},
                    "net_profit_actual": D(net)}
        rep = {"from": date(2026, 8, 1),
               "rows": [month("2026-08", "0"), month("2026-09", "-10"), month("2026-10", "5")]}
        aug, sep, oct_ = reports.monthly_rows(rep)
        assert aug["change"] is None
        assert sep["change"] == -10 and sep["change_pct"] is None  # nothing to divide by
        assert oct_["change"] == 15 and oct_["change_pct"] == D("150.0")  # up from a loss

    def test_a_month_cut_by_the_period_start_is_not_compared(self, db):
        scenario(db)  # Oct 1: net 9, Oct 2: net 10
        revenue(db, device(db, "Rig-Nov"), gross="25", start=local(24 * 31), end=local(24 * 32))
        distribution.recompute_range(db, CTX, date(2026, 11, 1), date(2026, 11, 1), NOW)
        # the default "last 30 days" shape: the period starts mid-October
        cut = reports.daily_rows(db, date(2026, 10, 2), date(2026, 11, 1))
        oct_, nov = reports.monthly_rows(cut)
        assert oct_["net_profit_actual"] == 10 and nov["net_profit_actual"] == 25
        assert (nov["previous_net"], nov["change"], nov["change_pct"]) == (None, None, None)
        # from the 1st, October is whole and November is compared with it
        whole = reports.monthly_rows(reports.daily_rows(db, DAY, date(2026, 11, 1)))
        assert whole[1]["previous_net"] == 19 and whole[1]["change"] == 6
        # "all days": the period starts where the data starts, so that first month counts
        assert reports.monthly_rows(cut, whole_first_month=True)[1]["change"] == 15

    def test_total_electricity_share_comes_from_the_backend(self):
        assert reports.electricity_pct(D("2.5"), D("20")) == D("12.5")
        assert reports.electricity_pct(D("1"), D("3")) == D("33.3")
        assert reports.electricity_pct(D("1"), D("0")) is None

    def test_per_machine_rows_add_up_to_the_totals(self, db):
        p1, p2, dev = scenario(db)
        other = device(db, "Rig-2")
        device_asset(db, other, {p1: "100"})
        revenue(db, other, gross="3", start=local(0, 2), end=local(24, 2))
        db.add(Expense(incurred_on=date(2026, 10, 2), category=ExpenseCategory.INTERNET,
                       description="isp", amount_usd=D(2),
                       allocation=ExpenseAllocation.DEVICE_ONLY, device_id=other.id))
        pool = ownership.create_asset(db, CTX, kind=AssetKind.SHARED_POOL, name="Pool",
                                      ownership_method=OwnershipMethod.FIXED_PERCENT)
        ownership.set_ownership(db, CTX, asset_id=pool.id, effective_from=date(2026, 1, 1),
                                method=OwnershipMethod.FIXED_PERCENT,
                                shares={p1.id: D(50), p2.id: D(50)})
        db.add(Expense(incurred_on=DAY, category=ExpenseCategory.INTERNET, description="pool",
                       amount_usd=D("1.5"), allocation=ExpenseAllocation.SHARED_POOL,
                       asset_id=pool.id))
        db.flush()
        distribution.recompute_range(db, CTX, DAY, date(2026, 10, 2), NOW)
        rep = reports.daily_rows(db, DAY, date(2026, 10, 3))
        machines, totals = rep["machines"], rep["totals"]
        assert [m["device_id"] for m in machines] == [dev.id, other.id]
        rig1, rig2 = machines
        assert rig1["name"] == "Rig-1" and rig1["days"] == 2 and rig2["days"] == 2
        assert rig1["rental_revenue_actual"] == 6 and rig1["mining_revenue_actual"] == 10
        assert rig1["income"] == 20  # rental 6 + mining 10 + unconfirmed 4
        assert rep["shared_costs"] == D("1.5")
        for k in ("rental_revenue_actual", "mining_revenue_actual", "mining_revenue_unconfirmed",
                  "fees", "electricity_cost"):
            assert sum((m[k] for m in machines), D(0)) == totals[k], k
        # machines + shared costs = totals
        def machines_sum(k):
            return sum((m[k] for m in machines), D(0))

        assert machines_sum("other_expenses") + rep["shared_costs"] == totals["other_expenses"]
        assert machines_sum("net_profit_actual") - rep["shared_costs"] == totals[
            "net_profit_actual"]
        # totals are the daily rows added up, and the dashboard reads these same totals
        for k in ("net_profit_actual", "electricity_cost", "other_expenses"):
            assert sum((r[k] for r in rep["rows"]), D(0)) == totals[k]
        assert rig1["net_per_day"] == (rig1["net_profit_actual"] / 2).quantize(D("0.00000001"))
        # the electricity page's per-machine figures over the same rows
        for m in machines:
            rows = list(db.scalars(select(DailyDevicePnl).where(
                DailyDevicePnl.device_id == m["device_id"], DailyDevicePnl.day >= DAY,
                DailyDevicePnl.day <= date(2026, 10, 3))))
            fig = electricity._figures(rows)  # noqa: SLF001
            assert (m["electricity_cost"], m["income"], m["electricity_pct"]) == (
                fig["cost_usd"], fig["income_usd"], fig["share_pct"])
        income = machines_sum("income")
        assert income == (totals["rental_revenue_actual"] + totals["mining_revenue_actual"]
                          + totals["mining_revenue_unconfirmed"])
        assert rep["electricity_pct"] == electricity._share(totals["electricity_cost"], income)  # noqa: SLF001
        # partner money is unchanged by the per-machine rows
        assert sum(totals["partners"].values()) == totals["net_profit_actual"]

    def test_per_machine_rows_for_one_device_have_no_shared_costs(self, db):
        _, _, dev = scenario(db)
        rep = reports.daily_rows(db, DAY, date(2026, 10, 2), dev.id)
        assert rep["shared_costs"] == 0
        (m,) = rep["machines"]
        assert m["net_profit_actual"] == rep["totals"]["net_profit_actual"]

    def test_day_detail_explains_the_numbers(self, db):
        p1, _, dev = scenario(db)
        detail = reports.day_detail(db, DAY)
        (d,) = detail["devices"]
        assert d["device_name"] == "Rig-1" and d["net_profit_actual"] == 9
        sources = {x["source"] for x in d["inputs"]["revenue"]}
        assert sources == {"platform_reported"}
        assert d["inputs"]["not_recognized"][0]["source"] == "wallet_payout"
        realized = [a for a in detail["allocations"] if a["nature"] == "realized"]
        assert {a["partner_id"] for a in realized} >= {p1.id}

    def test_presets_and_validation(self, db):
        assert reports.resolve_period(db, None, DAY, DAY) == (DAY, DAY)
        with pytest.raises(reports.ReportError):
            reports.resolve_period(db, None, date(2026, 10, 2), DAY)
        with pytest.raises(reports.ReportError):
            reports.resolve_period(db, "fortnight", None, None)
        start, end = reports.resolve_period(db, "last_30_days", None, None)
        assert (end - start).days == 29


class TestExports:
    def test_csv_exact_values_and_bom(self, db):
        scenario(db)
        rep = reports.daily_rows(db, DAY, date(2026, 10, 2))
        text = exports.to_csv(rep, "en").decode("utf-8")
        assert text.startswith("﻿")
        rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
        assert rows[0][0] == "Date" and rows[0][-1] == "computed"
        assert rows[1][0] == "2026-10-01" and D(rows[1][13]) == D("9")  # net, after the coins
        assert rows[-1][0] == "Total"
        assert "E-" not in text  # zeros are "0.00000000", never scientific notation

    def test_arabic_csv_headers(self, db):
        scenario(db)
        text = exports.to_csv(reports.daily_rows(db, DAY, DAY), "ar").decode("utf-8")
        assert "صافي الربح" in text

    def test_xlsx_opens(self, db):
        from openpyxl import load_workbook

        scenario(db)
        wb = load_workbook(io.BytesIO(exports.to_xlsx(reports.daily_rows(db, DAY, DAY), "ar")))
        ws = wb.active
        assert ws.sheet_view.rightToLeft and ws["A1"].value == "التاريخ"
        assert ws["N2"].value == 9  # net, after the coins' price change

    def test_pdf_renders_arabic(self, db):
        scenario(db)
        pdf = exports.to_pdf(reports.daily_rows(db, DAY, date(2026, 10, 2)), "ar")
        assert pdf.startswith(b"%PDF") and len(pdf) > 1000


class TestApi:
    def seed(self, api):
        with api.session() as s:
            dev = Device(name="Rig-API", device_type=DeviceType.GPU_RIG)
            s.add(dev)
            s.flush()
            pid = s.scalar(select(Platform.id).where(Platform.code == "manual"))
            s.add(
                RevenueRecord(
                    platform_id=pid,
                    source_record_id="rep-1",
                    device_id=dev.id,
                    stream=RevenueStream.MINING,
                    nature=RevenueNature.ACTUAL,
                    source=RevenueSource.PLATFORM_REPORTED,
                    period_start=local(0),
                    period_end=local(24),
                    currency="USD",
                    gross_amount=D(5),
                    fee_amount=D(0),
                    net_amount=D(5),
                )
            )
            s.commit()

    def test_daily_monthly_day_and_exports(self, api):
        csrf = logged_in(api, "pm", Role.PARTNER_MANAGER)
        self.seed(api)
        api.client.post(
            "/api/accounting/recompute",
            json={"from": "2026-10-01", "to": "2026-10-01"},
            headers={"X-CSRF-Token": csrf},
        )
        c = api.client
        daily = c.get("/api/reports/daily?from=2026-10-01&to=2026-10-02").json()
        assert [r["computed"] for r in daily["rows"]] == [True, False]
        assert D(daily["rows"][0]["net_profit_actual"]) == 5
        assert isinstance(daily["rows"][0]["net_profit_actual"], str)
        assert "E-" not in str(daily)  # plain decimal notation in JSON too
        (machine,) = daily["machines"]
        assert machine["name"] == "Rig-API" and D(machine["net_profit_actual"]) == 5
        assert machine["days"] == 1 and D(daily["shared_costs"]) == 0
        monthly = c.get("/api/reports/monthly?from=2026-10-01&to=2026-10-02").json()
        assert monthly["rows"][0]["month"] == "2026-10"
        assert monthly["rows"][0]["change"] is None
        assert c.get("/api/reports/day/2026-10-01").json()["devices"][0]["device_name"] == "Rig-API"
        for fmt, magic in (("csv", b"\xef\xbb\xbf"), ("xlsx", b"PK"), ("pdf", b"%PDF")):
            r = c.get(
                f"/api/reports/daily/export?from=2026-10-01&to=2026-10-02&format={fmt}&lang=ar"
            )
            assert r.status_code == 200 and r.content.startswith(magic), fmt
            assert "attachment" in r.headers["content-disposition"]

    def test_preset_and_errors(self, api):
        logged_in(api, "v", Role.VIEWER)
        assert api.client.get("/api/reports/daily?preset=last_7_days").json()["rows"].__len__() == 7
        assert api.client.get("/api/reports/daily").status_code == 422
        assert api.client.get("/api/reports/daily?preset=forever").status_code == 422

    def test_requires_login(self, api):
        assert api.client.get("/api/reports/daily?preset=today").status_code == 401
