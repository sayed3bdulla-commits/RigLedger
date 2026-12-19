"""Round 6 (2026-12-19): any local currency, chosen in Settings («حرية اختيار اي عملة»).

The books keep the token LOCAL for it whatever it is; its code, names, decimals and sub-unit live
in the settings. Here: a 2-decimal currency (Saudi riyal, halala), a panel kept in dollars only,
the lock once something is stored in it, and the rate read once a day (HTTP mocked)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import delete, select

from app.models import FxRate, RevenueRecord
from app.models.common import Role
from app.services import (
    catalog,
    electricity,
    invoice,
    invoice_pdf,
    local_currency,
    partner_period,
)
from app.services import settings as cfg_service
from tests import test_auth_api
from tests.test_accounting import CTX, tariff
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration

SAR = {"code": "SAR", "name_en": "Saudi riyals", "name_ar": "الريال السعودي",
       "symbol_en": "SR", "symbol_ar": "ر.س", "decimals": 2, "subunit_en": "halalas",
       "subunit_ar": "هللة"}
USD = {"code": "USD", "name_en": "US dollars", "name_ar": "الدولار الأمريكي",
       "symbol_en": "$", "symbol_ar": "$", "decimals": 3, "subunit_en": "cents",
       "subunit_ar": "سنت"}


def h(csrf):
    return {"X-CSRF-Token": csrf}


def choose(db, fields, rate=None):
    """The install's currency, as Settings would set it, with its rate (USD for one)."""
    local_currency.set_currency(db, CTX, fields)
    if rate is not None:
        db.add(FxRate(base="LOCAL", quote="USD", rate=D(rate), source="test",
                      as_of=datetime(2026, 10, 1, tzinfo=UTC)))
        db.flush()


# ---------------------------------------------------------------- the setting


class TestTheSetting:
    def test_the_owner_keeps_bahraini_dinars_with_the_peg(self, db):
        view = local_currency.view(db)
        assert {k: view[k] for k in ("code", "decimals", "symbol_ar", "subunit_en")} == {
            "code": "BHD", "decimals": 3, "symbol_ar": "د.ب", "subunit_en": "fils"}
        assert view["subunit_factor"] == 1000 and view["is_usd"] is False
        assert view["auto_rate"] is False
        assert D(view["rate"]["usd_per_unit"]) * D("0.376") - 1 < D("1e-15")
        assert view["rate"]["source"] == local_currency.SEED_SOURCE

    def test_a_new_install_picks_riyals_and_the_dinar_peg_goes(self, db):
        assert local_currency.in_use_count(db) == 0
        choose(db, SAR)
        cur = local_currency.current(db)
        assert (cur.code, cur.decimals, cur.quantum, cur.subunit_factor) == (
            "SAR", 2, D("0.01"), 100)
        assert local_currency.view(db)["rate"] is None  # the dinar's peg is not the riyal's
        assert not local_currency.has_rate(db)

    def test_a_bare_rate_locks_nothing_and_goes_with_its_currency(self, db):
        """SIM-06: a rate alone is not "in use"; a new code drops it as it drops the peg."""
        choose(db, SAR, rate="0.2666")
        assert local_currency.in_use_count(db) == 0
        assert local_currency.view(db)["in_use"] is False
        local_currency.set_currency(db, CTX, {**SAR, "code": "AED", "name_en": "Dirhams"})
        assert local_currency.current(db).code == "AED"
        assert local_currency.view(db)["rate"] is None and not local_currency.has_rate(db)

    def test_once_something_is_stored_the_code_and_decimals_are_locked(self, db):
        choose(db, SAR, rate="0.2666")
        catalog.create_tariff(db, CTX, effective_from=date(2026, 11, 1), amount=D("0.18"),
                              currency="LOCAL")
        assert local_currency.in_use_count(db) == 1
        assert local_currency.view(db)["in_use"] is True
        for change in ({"decimals": 3}, {"code": "AED"}, USD):
            with pytest.raises(local_currency.CurrencyError) as err:
                local_currency.set_currency(db, CTX, {**SAR, **change})
            assert err.value.code == "currency_in_use" and err.value.count == 1
        # names and signs can always change
        local_currency.set_currency(db, CTX, {**SAR, "name_en": "Riyals", "symbol_en": "SAR"})
        assert local_currency.current(db).name_en == "Riyals"

    @pytest.mark.parametrize("bad", [
        {"code": "sa"}, {"code": "S4R"}, {"code": "LOCAL"}, {"code": None}, {"decimals": 4},
        {"decimals": -1}, {"decimals": "2"}, {"decimals": True}, {"name_en": ""},
        {"symbol_ar": "x" * 13}, {"name_ar": 5},
    ])
    def test_a_bad_currency_is_refused(self, db, bad):
        with pytest.raises(local_currency.CurrencyError) as err:
            local_currency.validate({**SAR, **bad})
        assert err.value.code == "bad_currency"

    def test_no_decimals_no_subunit(self, db):
        cur = local_currency.validate({**SAR, "code": "JPY", "decimals": 0})
        assert cur.subunit_en is None and cur.subunit_factor is None and cur.quantum == 1

    def test_the_env_only_seeds(self):
        # Nothing in the env: US dollars only (a new install is neutral).
        assert local_currency.seed_fields(SimpleNamespace())["code"] == "USD"
        assert local_currency.seed_fields(SimpleNamespace(local_currency="BHD")) == (
            local_currency.BAHRAINI_DINAR.fields())
        mine = local_currency.seed_fields(SimpleNamespace(
            local_currency="sar", local_currency_label_ar="ر.س", local_currency_name_en="",
            local_currency_name_ar="الريال السعودي", local_currency_subunit_en="",
            local_currency_subunit_ar="", local_currency_decimals=None,
            local_currency_symbol_en=""))
        assert mine == {"code": "SAR", "name_en": "SAR", "name_ar": "الريال السعودي",
                        "symbol_en": "SAR", "symbol_ar": "ر.س", "decimals": 2,
                        "subunit_en": None, "subunit_ar": None}
        usd = local_currency.seed_fields(SimpleNamespace(local_currency="USD",
                                                         local_currency_decimals=3))
        assert usd["decimals"] == 2
        # An upgrade that holds dinars keeps them, whatever the env says.
        assert local_currency.seed_fields(SimpleNamespace(local_currency="EUR"), "BHD")[
            "code"] == "BHD"


# ---------------------------------------------------------------- the API


class TestApi:
    def test_settings_answers_the_whole_currency(self, api):
        logged_in(api)
        body = api.client.get("/api/settings").json()
        cur = body["local_currency"]
        assert set(cur) == {"code", "name_en", "name_ar", "symbol_en", "symbol_ar", "decimals",
                            "subunit_en", "subunit_ar", "subunit_factor", "is_usd", "rate",
                            "auto_rate", "in_use"}
        assert cur["code"] == "BHD" and cur["rate"]["usd_per_unit"].startswith("2.6595744")
        assert cur["rate"]["kind"] == "peg"  # L2: the card says "fixed peg", not a 2000 date
        assert local_currency.AUTO_KEY not in body  # it is inside `local_currency`

    def test_choose_rate_lock_and_refusals(self, api):
        csrf = logged_in(api)
        r = api.client.put("/api/settings/local_currency", json=SAR, headers=h(csrf))
        assert r.status_code == 200, r.text
        assert r.json()["code"] == "SAR" and r.json()["rate"] is None
        assert r.json()["in_use"] is False and r.json()["subunit_factor"] == 100
        r = api.client.put("/api/settings/local_currency", json={**SAR, "code": "sar!"},
                           headers=h(csrf))
        assert r.status_code == 422 and r.json()["detail"] == "bad_currency"
        r = api.client.put("/api/settings/local_currency/rate", json={"usd_per_unit": "0"},
                           headers=h(csrf))
        assert r.status_code == 422 and r.json()["detail"] == "bad_currency"
        r = api.client.put("/api/settings/local_currency/rate", json={"usd_per_unit": "0.2666"},
                           headers=h(csrf))
        assert r.status_code == 200, r.text
        assert r.json()["rate"]["usd_per_unit"].startswith("0.2666")
        assert r.json()["rate"]["source"] == "manual" and r.json()["in_use"] is False
        assert r.json()["rate"]["kind"] == "manual"
        r = api.client.post("/api/tariffs", json={"effective_from": "2026-11-01",
                                                   "amount": "0.18", "currency": "LOCAL"},
                            headers=h(csrf))
        assert r.status_code == 201, r.text
        assert r.json()["currency"] == "LOCAL" and r.json()["amount"].startswith("0.18")
        r = api.client.put("/api/settings/local_currency", json={**SAR, "decimals": 3},
                           headers=h(csrf))
        assert r.status_code == 409
        assert r.json()["detail"] == "currency_in_use" and r.json()["count"] == 1
        r = api.client.put("/api/settings/local_currency", json={**SAR, "name_en": "Riyals"},
                           headers=h(csrf))
        assert r.status_code == 200 and r.json()["name_en"] == "Riyals"
        r = api.client.put("/api/settings/local_currency/auto_rate", json={"value": True},
                           headers=h(csrf))
        assert r.status_code == 200 and r.json()["auto_rate"] is True
        got = api.client.get("/api/settings").json()["local_currency"]
        assert got["auto_rate"] is True and got["code"] == "SAR"
        # the generic setter can't reach them
        r = api.client.put("/api/settings/local_currency_auto_rate", json={"value": False},
                           headers=h(csrf))
        assert r.status_code == 422

    def test_admin_only(self, api):
        csrf = logged_in(api, "pm", Role.PARTNER_MANAGER)
        r = api.client.put("/api/settings/local_currency", json=SAR, headers=h(csrf))
        assert r.status_code == 403

    def test_it_asks_for_the_action_password(self, api_conn):
        gate = test_auth_api.TestActionPassword()
        strict, csrf = gate.setup_gate(api_conn)
        gate.set_password(strict, csrf)
        r = strict.client.put("/api/settings/local_currency", json=SAR, headers=h(csrf))
        assert r.status_code == 428
        r = strict.client.put("/api/settings/local_currency/rate", json={"usd_per_unit": "1"},
                              headers=h(csrf))
        assert r.status_code == 428
        r = strict.client.put("/api/settings/local_currency", json=SAR,
                              headers={**h(csrf), "X-Action-Password": gate.ACTION})
        assert r.status_code == 200, r.text

    def test_an_older_client_sending_bhd_means_local(self, api):
        csrf = logged_in(api)
        r = api.client.put("/api/settings/display_currency", json={"value": "BHD"},
                           headers=h(csrf))
        assert r.status_code == 200 and r.json()["value"] == "LOCAL"


# ---------------------------------------------------------------- a 2-decimal currency


class TestRiyals:
    def test_electricity_page_in_riyals_to_the_halala(self, db):
        choose(db, SAR, rate="0.2666")
        summary = {"local_usd": D("0.2666"), "projected_month_usd": D("10"),
                   "projected_month_kwh": D("100")}
        v = electricity.overview(db, "gpu", 30, summary)
        assert v["projection"]["local"] == D("37.51")  # 10 / 0.2666, two places
        assert v["local_usd"] == D("0.2666")

    def test_partner_price_bill_and_invoice_in_riyals(self, db, monkeypatch):
        from tests.test_electricity_bill import enter
        from tests.test_partner_price import DAY1, day_of, priced, today_is, world

        choose(db, SAR, rate="0.25")
        p, rig, ids = world(db)
        tariff(db, "0.10")
        priced(db, monkeypatch, ids["A"], "0.20", "LOCAL")  # 20 halala a kWh = $0.05
        assert local_currency.in_use_count(db) == 1  # the price (a rate alone locks nothing)
        day_of(db, rig, DAY1)
        out = partner_period.partner_period(db, "gpu", ids["A"], DAY1, DAY1)
        [proj] = out["projects"]
        assert proj["price"]["local_per_kwh"] == D("0.20")
        assert proj["price"]["usd_per_kwh"] == D("0.0500")
        cost = out["electricity"]["cost_local"]
        assert cost == (out["totals"]["electricity"] / D("0.25")).quantize(D("0.01"))
        assert cost.as_tuple().exponent == -2
        assert out["electricity"]["local_usd"] == D("0.25")
        # a bill in riyals: 8 SAR = $2
        today_is(monkeypatch, DAY1 + timedelta(days=1))
        bill = enter(db, monkeypatch, p, {**ids, "C": ids["B"]}, "8", "LOCAL", start=DAY1,
                     end=DAY1)
        assert bill.currency == "LOCAL" and bill.amount_usd == D(2)
        inv = invoice.build(db, "gpu", ids["A"], DAY1, DAY1 + timedelta(days=1))
        m = inv["money"]
        assert inv["local_currency"]["code"] == "SAR"
        assert D(m["net_local"]) == (D(m["net_usd"]) / D("0.25")).quantize(D("0.01"))
        assert D(m["total_local"]).as_tuple().exponent == -2
        t_ar = invoice_pdf._texts("ar", invoice_pdf.currency_of(inv))  # noqa: SLF001
        t_en = invoice_pdf._texts("en", invoice_pdf.currency_of(inv))  # noqa: SLF001
        assert t_ar["cur"] == "ر.س" and t_ar["minor"] == "({f} هللة)"
        assert t_en["tariff_v"] == "{v} SAR per kWh" and "Saudi riyals" in t_en["n3"]
        for lang in ("ar", "en"):
            assert invoice_pdf.render(inv, lang).startswith(b"%PDF")
        # an invoice made before kept no currency: the panel's now is used
        old = {k: v for k, v in inv.items() if k != "local_currency"}
        assert invoice_pdf.currency_of(old)["code"] == "BHD"
        assert invoice_pdf.currency_of(old, local_currency.current(db).fields())["code"] == "SAR"

    def test_a_sale_in_riyals_has_two_places(self, db):
        from app.services import wallet_sales

        choose(db, SAR, rate="0.25")
        with pytest.raises(wallet_sales.SaleError, match="2 decimal places"):
            wallet_sales._usd(db, D("1.005"), "LOCAL")  # noqa: SLF001
        assert wallet_sales._usd(db, D("4.00"), "LOCAL") == D(1)  # noqa: SLF001

    def test_no_rate_refuses_a_local_price(self, db, monkeypatch):
        from app.services import partner_price
        from tests.test_partner_price import priced, world

        choose(db, SAR)
        _p, _rig, ids = world(db)
        with pytest.raises(partner_price.PriceError, match="no rate"):
            priced(db, monkeypatch, ids["A"], "0.20", "LOCAL")


# ---------------------------------------------------------------- dollars only


class TestDollarsOnly:
    def test_usd_needs_no_rate_and_keeps_two_places(self, db, monkeypatch):
        from tests.test_partner_price import DAY1, day_of, priced, world

        choose(db, USD)
        cur = local_currency.current(db)
        assert cur.is_usd and cur.decimals == 2 and cur.subunit_factor == 100
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        assert local_currency.view(db)["rate"] == {"usd_per_unit": "1", "as_of": None,
                                                   "source": "usd", "kind": "usd", "id": None}
        with pytest.raises(local_currency.CurrencyError):
            local_currency.set_rate(db, CTX, "1")
        _p, rig, ids = world(db)
        tariff(db, "0.10")
        priced(db, monkeypatch, ids["A"], "0.05", "LOCAL")
        day_of(db, rig, DAY1)
        out = partner_period.partner_period(db, "gpu", ids["A"], DAY1, DAY1)
        assert out["electricity"]["local_usd"] == 1
        assert out["projects"][0]["price"]["usd_per_kwh"] == D("0.05")
        assert out["electricity"]["cost_local"] == out["totals"]["electricity"].quantize(
            D("0.01"))
        inv = invoice.build(db, "gpu", ids["A"], DAY1, DAY1 + timedelta(days=1))
        assert inv["local_currency"]["is_usd"] is True
        t = invoice_pdf._texts("en", invoice_pdf.currency_of(inv))  # noqa: SLF001
        assert t["n3"] == "Amounts in US dollars."
        assert invoice_pdf.render(inv, "en").startswith(b"%PDF")

    def test_a_bill_and_a_sale_in_local_dollars_are_dollars(self, db, monkeypatch):
        from app.services import wallet_sales
        from tests.test_electricity_bill import enter, world

        choose(db, USD)
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        p, _rig, ids = world(db)
        bill = enter(db, monkeypatch, p, ids, "20", "LOCAL")
        assert bill.amount_usd == D(20)
        assert wallet_sales._usd(db, D("4.25"), "LOCAL") == D("4.25")  # noqa: SLF001

    def test_manual_income_in_local_dollars_is_stored_in_dollars(self, api):
        from tests.test_accounting import device

        csrf = logged_in(api)
        with api.session() as s:
            choose(s, USD)
            dev_id = device(s, "Rig-USD").id
            s.commit()
        r = api.client.post("/api/mining/manual", json={
            "device_id": dev_id, "day": "2026-11-01", "amount": "3", "currency": "LOCAL"},
            headers=h(csrf))
        assert r.status_code == 201, r.text
        with api.session() as s:
            row = s.get(RevenueRecord, r.json()["id"])
            assert row.currency == "USD" and row.usd_net_amount == 3


# ---------------------------------------------------------------- the daily rate


def er_api(rates: dict | None = None, status: int = 200, calls: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "open.er-api.com"
        if calls is not None:
            calls.append(request.url)
        body = {"result": "success", "base_code": "USD", "rates": rates or {}}
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


NOW = datetime(2026, 12, 19, 9, tzinfo=UTC)


class TestAutoRate:
    def client(self, transport):
        return httpx.Client(transport=transport)

    def test_off_by_default_nothing_is_asked(self, db):
        calls: list = []
        with self.client(er_api({"BHD": 0.376}, calls=calls)) as http:
            assert local_currency.auto_rate(db, http, NOW) is None
        assert calls == []

    def test_on_it_stores_the_rate_once_a_day(self, db):
        local_currency.set_auto_rate(db, CTX, True)
        calls: list = []
        with self.client(er_api({"BHD": 0.376, "SAR": 3.75}, calls=calls)) as http:
            got = local_currency.auto_rate(db, http, NOW)
            assert got == {"code": "BHD", "usd_per_unit": str(local_currency.fetch_rate(
                http, "BHD"))}
            again = local_currency.auto_rate(db, http, NOW + timedelta(hours=5))
            assert again == {"skipped": "read less than a day ago"}
            local_currency.auto_rate(db, http, NOW + timedelta(days=1, minutes=1))
        assert len(calls) == 3  # two passes a day apart (and fetch_rate above)
        rows = db.scalars(select(FxRate).where(FxRate.source == "open.er-api")).all()
        assert len(rows) == 2 and all(r.base == "LOCAL" for r in rows)
        assert abs(rows[0].rate * D("0.376") - 1) < D("1e-15")
        assert local_currency.usd_per_unit(db, NOW + timedelta(hours=1)) == rows[0].rate

    @pytest.mark.parametrize("transport", [
        er_api({"BHD": 0.376}, status=503),
        er_api({"SAR": 3.75}),  # no rate for the code
        er_api({"BHD": 0}),
        er_api({"BHD": "x"}),
        httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")),
        httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))),
    ])
    def test_a_failure_keeps_the_last_rate_and_never_raises(self, db, transport):
        local_currency.set_auto_rate(db, CTX, True)
        before = local_currency.usd_per_unit(db)
        with self.client(transport) as http:
            got = local_currency.auto_rate(db, http, NOW)
        assert "error" in got
        assert local_currency.usd_per_unit(db) == before
        assert db.scalars(select(FxRate).where(FxRate.source == "open.er-api")).all() == []

    def test_dollars_need_no_reading(self, db):
        choose(db, USD)
        local_currency.set_auto_rate(db, CTX, True)
        calls: list = []
        with self.client(er_api({}, calls=calls)) as http:
            assert local_currency.auto_rate(db, http, NOW) is None
        assert calls == []

    def test_the_sync_pass_reads_it(self, db, monkeypatch):
        from app.core.config import Settings
        from app.services import sync

        local_currency.set_auto_rate(db, CTX, True)
        db.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "open.er-api.com":
                return httpx.Response(200, json={"result": "success", "rates": {"BHD": 0.376}})
            return httpx.Response(503, json={})
        settings = Settings(_env_file=None, app_env="test", market_enabled=False)
        summary = sync.run_pass(db, settings, transport=httpx.MockTransport(handler),
                                now=NOW, sleep=lambda _s: None)
        assert summary["local_rate"]["code"] == "BHD"
        assert db.scalar(select(FxRate.id).where(FxRate.source == "open.er-api")) is not None



def test_an_older_client_sending_bhd_in_a_body_means_local():
    from pydantic import TypeAdapter

    from app.api.partners import BillIn, PriceIn
    from app.schemas.types import LocalOrUsd

    assert TypeAdapter(LocalOrUsd).validate_python("BHD") == "LOCAL"
    assert TypeAdapter(LocalOrUsd).validate_python("LOCAL") == "LOCAL"
    assert PriceIn(amount=D("0.01"), currency="BHD").currency == "LOCAL"
    assert BillIn(project_id=1, period_start=date(2026, 11, 1), period_end=date(2026, 11, 2),
                  amount=D(8), currency="bhd", partner_ids=[1]).currency == "LOCAL"
    with pytest.raises(ValueError):
        TypeAdapter(LocalOrUsd).validate_python("SAR")  # the real code is not a stored token


def test_an_older_client_adding_a_bhd_rate_sets_the_local_one(api):
    csrf = logged_in(api)
    r = api.client.post("/api/fx-rates", json={"base": "bhd", "rate": "2.65",
                                               "as_of": "2026-11-01T00:00:00Z"}, headers=h(csrf))
    assert r.status_code == 201 and r.json()["base"] == "LOCAL"
    assert all(x["base"] == "LOCAL" for x in api.client.get("/api/fx-rates?base=BHD").json())


# ---------------------------------------------------------------- local amounts (round 7)


class TestLocalAmounts:
    """ACC-07 / L3: a tariff or an expense entered in the local currency is kept as entered; a
    tariff follows the rate day by day; every stored local amount locks the currency."""

    def _rates(self, db):
        db.execute(delete(FxRate).where(FxRate.base == "LOCAL"))
        for rate, day in (("2.65", datetime(2026, 10, 1, tzinfo=UTC)),
                          ("2.00", datetime(2026, 12, 2, tzinfo=UTC))):
            db.add(FxRate(base="LOCAL", quote="USD", rate=D(rate), source="test", as_of=day))
        db.flush()

    def test_a_local_tariff_follows_the_rate_day_by_day(self, db):
        self._rates(db)
        row = catalog.create_tariff(db, CTX, effective_from=date(2026, 11, 1),
                                    amount=D("0.010"), currency="LOCAL")
        assert (row.amount, row.currency) == (D("0.010"), "LOCAL")
        nov = cfg_service.tariff_on(db, date(2026, 11, 5))
        dec = cfg_service.tariff_on(db, date(2026, 12, 10))
        assert (nov.amount, nov.currency) == (D("0.010"), "LOCAL")
        assert nov.usd_per_kwh == D("0.0265") and dec.usd_per_kwh == D("0.0200")
        # an older client's USD price is a USD tariff
        old = catalog.create_tariff(db, CTX, effective_from=date(2026, 12, 15),
                                    usd_per_kwh=D("0.03"))
        assert (old.amount, old.currency, old.usd_per_kwh) == (D("0.03"), "USD", D("0.03"))
        assert cfg_service.tariff_on(db, date(2026, 12, 16)).usd_per_kwh == D("0.03")

    def test_a_local_expense_is_kept_as_entered(self, db):
        from app.models.common import ExpenseAllocation, ExpenseCategory

        self._rates(db)
        row = catalog.create_expense(
            db, CTX, incurred_on=date(2026, 12, 10), category=ExpenseCategory.INTERNET,
            description="isp", amount=D("15"), currency="LOCAL",
            allocation=ExpenseAllocation.EQUAL_PER_DEVICE)
        assert (row.amount, row.currency, row.amount_usd) == (D("15"), "LOCAL", D("30"))
        assert local_currency.in_use_count(db) == 1

    def test_no_rate_refuses_a_local_tariff(self, db):
        choose(db, SAR)
        with pytest.raises(catalog.CatalogError, match="no rate"):
            catalog.create_tariff(db, CTX, effective_from=date(2026, 11, 1), amount=D("0.1"),
                                  currency="LOCAL")

    def test_local_dollars_are_stored_as_dollars(self, db):
        choose(db, USD)
        row = catalog.create_tariff(db, CTX, effective_from=date(2026, 11, 1), amount=D("0.1"),
                                    currency="LOCAL")
        assert row.currency == "USD" and local_currency.in_use_count(db) == 0

    def test_every_stored_local_amount_counts(self, db):
        from app.models import ElectricityBill, Project, WalletSale

        choose(db, SAR, rate="0.25")
        proj = Project(name="L3", kind="gpu")
        db.add(proj)
        db.flush()
        db.add(ElectricityBill(project_id=proj.id, period_start=date(2026, 11, 1),
                               period_end=date(2026, 11, 30), amount=D("8"), currency="LOCAL",
                               amount_usd=D("2")))
        db.add(WalletSale(sold_on=date(2026, 11, 10), amount=D("4"), currency="LOCAL",
                          usd_amount=D("1"), market_usd=D("1")))
        db.flush()
        assert local_currency.in_use_count(db) == 2


class TestRateDates:
    """SIM-07: a past day in the local currency finds a rate; a rate can apply from a day; a rate
    can be deleted."""

    def test_a_day_before_the_first_rate_uses_it(self, db):
        choose(db, SAR)
        local_currency.set_rate(db, CTX, "0.2666", at=datetime(2026, 12, 19, tzinfo=UTC))
        got = cfg_service.to_usd(db, D("10"), "LOCAL", datetime(2026, 12, 10, tzinfo=UTC))
        assert got is not None and got[0] == D("2.666")

    def test_a_rate_applies_from_a_day(self, db, monkeypatch):
        from tests.test_partner_price import today_is

        choose(db, SAR)
        today_is(monkeypatch, date(2026, 12, 19))
        row = local_currency.set_rate(db, CTX, "0.25", applies_from=date(2026, 11, 1))
        assert row.as_of == datetime(2026, 10, 31, 21, tzinfo=UTC)  # Bahrain's midnight
        with pytest.raises(local_currency.CurrencyError):
            local_currency.set_rate(db, CTX, "0.26", applies_from=date(2026, 11, 1))

    def test_a_rate_is_deleted_through_the_api(self, api):
        csrf = logged_in(api)
        r = api.client.put("/api/settings/local_currency", json=SAR, headers=h(csrf))
        r = api.client.put("/api/settings/local_currency/rate",
                           json={"usd_per_unit": "0.26", "applies_from": "2026-11-01"},
                           headers=h(csrf))
        assert r.status_code == 200, r.text
        rate_id = r.json()["rate"]["id"]
        r = api.client.delete(f"/api/settings/local_currency/rate/{rate_id}", headers=h(csrf))
        assert r.status_code == 200 and r.json()["rate"] is None
        r = api.client.delete(f"/api/settings/local_currency/rate/{rate_id}", headers=h(csrf))
        assert r.status_code == 404
