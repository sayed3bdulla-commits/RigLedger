"""The overview page (GET /api/overview): every figure equals the same figure elsewhere.

One small world, through the real engine: two partners and one project with a rig rented on Clore,
a rig mining at a pool and a Salad machine with two entries; an ASIC in a project of its own.
Business day = Asia/Bahrain (UTC+3) from 00:00; "now" is 10 December 2026, 12:00."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.api import dashboard as dashboard_api
from app.models import (
    DailyDevicePnl,
    DeviceGpu,
    DevicePlatformLink,
    ElectricityTariff,
    FxRate,
    GpuModel,
    IntegrationAccount,
    Partner,
    Platform,
    PlatformSnapshot,
    Rental,
    SaladDemandSample,
    TelemetryReading,
    User,
)
from app.models.common import (
    PlatformRole,
    PricePeriodDb,
    RentalEvidence,
    RentalStatus,
    RevenueStream,
    Role,
    TelemetrySource,
)
from app.services import (
    accounting,
    distribution,
    dues,
    home,
    overview,
    project,
    reports,
    salad,
)
from tests.test_accounting import CTX, device, revenue
from tests.test_auth_api import logged_in
from tests.test_coin_value import mined  # noqa: F401 - a fixture used below
from tests.test_home import asic, pnl, pool_expense

pytestmark = pytest.mark.integration

TODAY = date(2026, 12, 10)
YESTERDAY = TODAY - timedelta(days=1)
FIRST = date(2026, 11, 20)  # the GPU side's first day with a row
ASIC_FIRST = date(2026, 11, 5)  # earlier, on the other side
SALAD_RATE = D("0.125")
CENT = D("0.01")
RATES = {"NVIDIA GeForce RTX 3080": SALAD_RATE}


def at(day: date, hour: float = 0) -> datetime:
    """Bahrain wall-clock time as an aware UTC datetime."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(hours=hour - 3)


NOW = at(TODAY, 12)


def days_from(first: date, last: date = TODAY) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


@pytest.fixture
def frozen(monkeypatch):
    for module in (accounting, reports, project, salad, dashboard_api):
        monkeypatch.setattr(module, "utcnow", lambda: NOW)


def rig(db, name, card):
    d = device(db, name)
    model = db.scalar(select(GpuModel.id).where(GpuModel.model_name == card))
    db.add(DeviceGpu(device_id=d.id, gpu_model_id=model, slot=0))
    db.flush()
    return d


def link(db, dev, code, role, since, **config):
    platform = db.scalar(select(Platform.id).where(Platform.code == code))
    account = IntegrationAccount(platform_id=platform, label=f"{code} {dev.id}", config=config)
    db.add(account)
    db.flush()
    db.add(DevicePlatformLink(device_id=dev.id, integration_account_id=account.id, role=role,
                              external_id=f"{code}-{dev.id}", active_from=since))
    db.flush()


def working(db, dev, start, hours, watts, *, every=5, util=100):
    """The agent's readings every `every` minutes (the last one speaks for a minute)."""
    db.add_all(TelemetryReading(
        device_id=dev.id, gpu_index=0, measured_at=start + timedelta(minutes=m),
        source=TelemetrySource.AGENT, power_w=D(watts), utilization_percent=D(util))
        for m in range(0, int(hours * 60) + 1, every))
    db.flush()


def seed(db, *, salad_busy_now=True):
    """The world above. Incomes: the Clore rig 4.50 a day (2.25 so far today) from 20 November, the
    miner 2.40 a day from 1 December, Salad 6.00 between its two entries (8 and 9 December)."""
    db.add_all([ElectricityTariff(effective_from=date(2026, 1, 1), usd_per_kwh=D("0.10")),
                ElectricityTariff(effective_from=date(2026, 1, 1), usd_per_kwh=D("0.05"),
                                  kind="asic")])
    for name, avg in RATES.items():
        db.add(SaladDemandSample(taken_at=NOW - timedelta(minutes=30), name=name,
                                 display_name=name, tier="high", utilization_pct=D(90),
                                 avg_rate=avg, variant_names=[]))
    clore, miner, chef = (rig(db, "Clore rig", "RTX 3090"), rig(db, "Miner", "RTX 3060"),
                          rig(db, "Chef", "RTX 3080"))
    link(db, clore, "clore", PlatformRole.RENTAL, FIRST)
    link(db, miner, "kryptex", PlatformRole.MINING, date(2026, 12, 1), coin="prl")
    db.add(Rental(platform_id=db.scalar(select(Platform.id).where(Platform.code == "clore")),
                  source_record_id="live", device_id=clore.id, started_at=at(date(2026, 12, 1)),
                  status=RentalStatus.ACTIVE, evidence=RentalEvidence.OBSERVED, price=D("4.80"),
                  price_period=PricePeriodDb.DAY, currency="USD"))
    for day in days_from(FIRST):
        half = day == TODAY
        working(db, clore, at(day), 10, 300)
        for n in range(1 if half else 2):  # credits at 11:00 and 23:00
            end = at(day, 11 + 12 * n)
            revenue(db, clore, stream=RevenueStream.RENTAL, gross="2.25", start=end, end=end,
                    usd_net_amount=D("2.25"))
        if day >= date(2026, 12, 1) and not half:
            revenue(db, miner, gross="2.40", start=at(day), end=at(day, 24),
                    usd_net_amount=D("2.40"))
            working(db, miner, at(day), 5, 200)
    working(db, clore, NOW - timedelta(minutes=30), 0.5, 300)
    working(db, miner, NOW - timedelta(minutes=30), 0.5, 200)
    working(db, chef, at(date(2026, 12, 8), 2), 4, 250)
    working(db, chef, at(YESTERDAY, 2), 8, 250)
    if salad_busy_now:
        working(db, chef, NOW - timedelta(minutes=30), 0.5, 250)
    main = project.save_project(
        db, CTX, None, "Main",
        [{"name": "Amal", "amount_usd": "600"}, {"name": "Badr", "amount_usd": "400"}],
        [clore.id, miner.id, chef.id], [])
    distribution.recompute_range(db, CTX, FIRST, TODAY, NOW)
    salad.add_machine(db, CTX, chef.id, date(2026, 12, 8), now=NOW)
    salad.add_entry(db, CTX, D(10), at(date(2026, 12, 8)), None, None, now=NOW)
    salad.add_entry(db, CTX, D(16), at(TODAY), None, None, now=NOW)
    amal, badr = (db.scalars(select(Partner).where(Partner.name == n)).one()
                  for n in ("Amal", "Badr"))
    return SimpleNamespace(clore=clore, miner=miner, chef=chef, main=main, amal=amal, badr=badr)


def seed_asic(db):
    """An ASIC in its own project, with rows older than the GPU side's."""
    miner1 = asic(db, "Miner 1")
    project.save_project(db, CTX, None, "Farm", [{"name": "Amal", "amount_usd": "100"}],
                         [miner1.id], [], "asic")
    for row in db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.device_id == miner1.id)):
        db.delete(row)
    db.flush()
    pnl(db, miner1, ASIC_FIRST, mining="5", elec="2", kwh_m="40")
    pnl(db, miner1, TODAY, mining="3", elec="4", kwh_m="80")
    for day in (ASIC_FIRST, TODAY):
        distribution.distribute_day(db, day, "allocate")
    return miner1


def linked(db, partner) -> User:
    return User(username="owner", partner_id=partner.id)


def ck(db, dev) -> str:
    return home._card_ident(db.scalars(select(DeviceGpu).where(
        DeviceGpu.device_id == dev.id)).one())


def statement_row(statement, partner):
    return next(p for p in statement["partners"] if p["id"] == partner.id)


class TestHero:
    def test_month_and_lifetime_are_the_sides_own_and_mine_the_partners_page(self, db, frozen):
        """Lead's decision, 2026-12-17: the side's figures as the reports count them (lifetime is
        the earnings page's), and the partner's part from their statement."""
        w = seed(db)
        seed_asic(db)  # the other side changes nothing here, not even "since"
        pool_expense(db, "gpu", YESTERDAY, "0.50")
        hero = overview.overview(db, "gpu", linked(db, w.amal), NOW)["hero"]
        month = project.partners_statement(db, "gpu", *reports.resolve_period(
            db, "this_month", None, None))
        dues.month_view(db, "gpu", dues.month_key(TODAY), month)  # as the page shows the month
        ever = project.partners_statement(db, "gpu", *reports.resolve_period(
            db, "all", None, None))
        for got, want, first in ((hero["month"], month, TODAY.replace(day=1)),
                                 (hero["lifetime"], ever, FIRST)):
            rep = reports.daily_rows(db, first, TODAY, kind="gpu")["totals"]
            # In the statement's cents (its totals row, `project.reconcile`).
            assert abs(got["revenue"] - (rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                                         + rep["mining_revenue_unconfirmed"])) <= CENT
            assert abs(got["electricity"] - rep["electricity_cost"]) <= CENT
            assert abs(got["net"] - rep["net_profit_actual"]) <= CENT
            assert {k: got[k] for k in ("revenue", "electricity", "net")} == {
                k: want["side"][k] for k in ("revenue", "electricity", "net")}
            assert got["mine"] == statement_row(want, w.amal)["net"]
            # Every cent reaches a partner but the pool expense, which only the side's net has.
            assert abs(got["unassigned_net"] + D("0.50")) <= D("0.01")
        ever_page = home.all_time(db, "gpu", NOW)["totals"]
        assert abs(hero["lifetime"]["revenue"] - ever_page["rental"] - ever_page["mining"]) <= CENT
        assert abs(hero["lifetime"]["electricity"] - ever_page["electricity"]) <= CENT
        assert abs(hero["lifetime"]["net"] - ever_page["net"]) <= CENT
        week = overview.overview(db, "gpu", None, NOW)["kpis"]["last_7d"]
        assert hero["month"]["revenue"] >= week  # the week lies inside December
        # The seeded incomes: 9 whole days of both, half of today's rental, Salad's 6.00.
        assert hero["month"]["revenue"] == 9 * D("6.90") + D("2.25") + 6
        assert hero["lifetime"]["revenue"] == hero["month"]["revenue"] + 11 * D("4.50")
        assert abs(hero["month"]["net"] - (hero["month"]["revenue"] - hero["month"]["electricity"]
                                           - D("0.50"))) <= CENT
        assert hero["month"]["electricity"] > 0
        assert hero["lifetime"]["since"] == FIRST

    def test_recovery_of_the_side_and_of_me(self, db, frozen):
        w = seed(db)
        got = overview.overview(db, "gpu", linked(db, w.badr), NOW)
        assert got["me"] == {"partner_id": w.badr.id, "name": "Badr"}
        rec = got["hero"]["recovery"]
        page = project.overview(db, "gpu")
        assert rec["capital"] == page["capital_usd"] == 1000
        assert rec["recovered"] == page["all_time"]["net"] > 0
        assert rec["remaining"] == 1000 - rec["recovered"]
        assert rec["recovered_pct"] == (rec["recovered"] / 10).quantize(D("0.1"))
        # Every result is the partners', so the average is the side's net over its 21 days.
        assert abs(rec["avg_daily"] - rec["recovered"] / 21) < D("0.0000001")
        assert rec["avg_daily"] * rec["days_left"] >= rec["remaining"]
        assert rec["avg_daily"] * (rec["days_left"] - 1) < rec["remaining"]
        ever = project.partners_statement(db, "gpu", FIRST, TODAY)
        theirs = statement_row(ever, w.badr)["recovery"]
        assert rec["mine"] == {k: theirs[k] for k in ("capital", "recovered", "remaining",
                                                     "recovered_pct")}
        assert rec["mine"]["capital"] == 400

    def test_a_project_without_contributions_recovers_nobodys_capital(self, db, frozen):
        """The panel makes a project for a new card by itself; until its contributions are entered
        its net is nobody's, so it can't shorten the others' recovery."""
        seed(db)
        before = overview.overview(db, "gpu", None, NOW)["hero"]
        new = rig(db, "New rig", "RTX 4090")
        project.sync_ownership(db, CTX)
        pnl(db, new, YESTERDAY, mining="50", elec="1", kwh_m="10")
        distribution.distribute_day(db, YESTERDAY, "allocate")
        assert any(p["incomplete"] and p["all_time"]["net"] == 49
                   for p in project.overview(db, "gpu")["projects"])
        after = overview.overview(db, "gpu", None, NOW)["hero"]
        assert after["recovery"] == before["recovery"]
        # The side earned it, nobody has it yet: in the side's net, and said so.
        assert after["lifetime"]["net"] == before["lifetime"]["net"] + 49
        assert after["lifetime"]["unassigned_net"] == before["lifetime"]["unassigned_net"] + 49
        assert after["month"]["unassigned_net"] == 49
        assert before["month"]["unassigned_net"] == D("0.00")

    def test_open_dues_are_the_dues_pages(self, db, frozen):
        w = seed(db)
        hero = overview.overview(db, "gpu", None, NOW)["hero"]
        page = dues.monthly(db, "gpu")
        assert (hero["open_due"], hero["open_count"]) == (page["open_usd"], page["open_count"])
        assert hero["open_count"] == 2 and hero["open_due"] > 0  # both partners' November
        dues.pay_month(db, CTX, "gpu", w.amal.id, "2026-11")
        after = overview.overview(db, "gpu", None, NOW)["hero"]
        assert after["open_count"] == 1 and after["open_due"] < hero["open_due"]

    def test_not_linked_to_a_partner(self, db, frozen):
        seed(db)
        got = overview.overview(db, "gpu", User(username="viewer"), NOW)
        assert got["me"] == {"partner_id": None, "name": None}
        hero = got["hero"]
        assert hero["month"]["mine"] is hero["lifetime"]["mine"] is hero["recovery"]["mine"] is None


class TestNowAndPulse:
    def test_the_pulse_is_the_dashboards_days(self, db, frozen):
        seed(db)
        pool_expense(db, "gpu", YESTERDAY, "0.50")
        got = overview.overview(db, "gpu", None, NOW)
        days = got["pulse"]["days"]
        dash = home.view(db, "gpu", 7, NOW)
        assert [d["day"] for d in days] == [d["day"] for d in dash["daily"]]
        assert days[-1]["day"] == TODAY
        for day, chart in zip(days, dash["daily"], strict=True):
            assert day["net"] == sum(chart["values"].values())
            rep = reports.daily_rows(db, day["day"], day["day"], kind="gpu", bills=False)["totals"]
            assert day["revenue"] == (rep["rental_revenue_actual"] + rep["mining_revenue_actual"]
                                      + rep["mining_revenue_unconfirmed"])
            assert day["electricity"] == rep["electricity_cost"]
            assert day["net"] == rep["net_profit_actual"]
        assert days[-2]["net"] == days[-2]["revenue"] - days[-2]["electricity"] - D("0.50")
        assert got["kpis"]["last_7d"] == sum(d["revenue"] for d in days)

    def test_last_24_hours_prorates_yesterday(self, db, frozen):
        seed(db)
        got = overview.overview(db, "gpu", None, NOW)
        yesterday, today = got["pulse"]["days"][-2:]
        # 12:00: the whole of today so far and the second half of yesterday.
        assert got["kpis"]["last_24h"] == (
            today["revenue"] + yesterday["revenue"] / 2).quantize(D("1e-8"))
        assert overview.last_24h_part(db, at(TODAY)) == 1  # midnight: all of yesterday
        assert overview.last_24h_part(db, at(TODAY, 18)) == D("0.25")

    def test_machines_states_sources_and_pace(self, db, frozen):
        w = seed(db)
        spare = rig(db, "Spare", "RTX 3070")  # added, never reported, no row yet
        got = overview.overview(db, "gpu", None, NOW)
        dash = home.view(db, "gpu", 7, NOW)
        fleet = {m["device_id"]: m for m in got["fleet"]}
        assert got["fleet"][0]["device_id"] == spare.id  # stopped ones first
        assert {d: (m["source"], m["state"]) for d, m in fleet.items()} == {
            w.clore.id: ("clore", "rented"), w.miner.id: ("mining", "mining"),
            w.chef.id: ("salad", "salad"), spare.id: ("none", "stopped")}
        assert fleet[w.clore.id]["key"] == ck(db, w.clore)
        assert fleet[spare.id]["per_hour"] is None
        # The rental's real income of the last 24 hours; Salad at its rate now.
        assert fleet[w.clore.id]["per_hour"] == D("4.50") / 24
        assert fleet[w.chef.id]["per_hour"] == SALAD_RATE
        # Mining with no rate now: its recent completed days' average (2.40), an estimate.
        assert (fleet[w.miner.id]["per_hour"], fleet[w.miner.id]["estimate"]) == (
            D("0.10"), True)
        assert fleet[w.clore.id]["estimate"] is False
        kpis, ahead = got["kpis"], got["projections"]
        assert kpis["per_day"] == dash["expected_day"] + SALAD_RATE * 24 + D("2.40")
        assert ahead["unpriced"] == []
        assert kpis["per_hour"] == (kpis["per_day"] / 24).quantize(D("1e-8"))
        assert kpis["estimate"] is True  # Salad's rate now
        assert (kpis["online"], kpis["machines"]) == (3, 4)
        assert (ahead["day"], ahead["month"]) == (kpis["per_day"], kpis["per_day"] * 30)
        # 300 + 200 + 250 W for a day at 0.10.
        assert dash["expected_electricity_day"] == D("1.80")
        assert ahead["net_day"] == kpis["per_day"] - D("1.80")
        assert ahead["top"] == {"key": ck(db, w.clore), "name": fleet[w.clore.id]["name"],
                                "per_day": D("4.50")}

    def test_a_stopped_salad_machine_earns_nothing_now(self, db, frozen):
        w = seed(db, salad_busy_now=False)
        got = overview.overview(db, "gpu", None, NOW)
        chef = next(m for m in got["fleet"] if m["device_id"] == w.chef.id)
        assert (chef["state"], chef["per_hour"]) == ("stopped", None)
        assert chef["since"] == at(YESTERDAY, 10)  # its last reading
        assert got["kpis"]["per_day"] == home.view(db, "gpu", 7, NOW)["expected_day"] + D("2.40")
        assert got["kpis"]["online"] == 2
        assert got["kpis"]["estimate"] is True  # the miner at its recent days' average

    def test_salads_estimate_is_in_no_income_or_net_figure(self, db, frozen):
        """Busy since the last entry: the estimate is in the books as an estimate only."""
        w = seed(db)
        salad.refresh_estimates(db, NOW)
        distribution.recompute_range(db, CTX, TODAY, TODAY, NOW)
        row = db.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == w.chef.id, DailyDevicePnl.day == TODAY)).one()
        assert row.rental_revenue_estimate > 0 and row.rental_revenue_actual == 0
        got = overview.overview(db, "gpu", None, NOW)
        assert got["pulse"]["days"][-1]["revenue"] == D("2.25")  # the Clore rig's
        assert got["hero"]["month"]["revenue"] == 9 * D("6.90") + D("2.25") + 6

    def test_balance_is_the_clore_wallet(self, db, frozen):
        w = seed(db)
        assert overview.balance(db, "gpu", NOW) == {"usd": None, "parts": []}
        db.add(FxRate(base="CLORE", quote="USD", rate=D("0.02"), as_of=NOW - timedelta(hours=1),
                      source="test"))
        account = db.scalars(select(DevicePlatformLink.integration_account_id).where(
            DevicePlatformLink.device_id == w.clore.id)).one()
        read_at = NOW - timedelta(minutes=10)
        db.add(PlatformSnapshot(
            integration_account_id=account, endpoint="wallets", captured_at=read_at,
            payload={"wallets": [
                {"name": "CLORE-Blockchain", "balance": "1000"},
                {"name": "USD-Blockchain", "balance": "1.5"}]}))
        db.flush()
        usd = overview.balance(db, "gpu", NOW)["usd"]
        assert usd == D("21.5")
        assert overview.overview(db, "gpu", None, NOW)["pulse"]["balance"] == {
            "usd": usd, "parts": [{"platform": "clore", "usd": usd, "read_at": read_at}]}
        assert overview.balance(db, "asic", NOW) == {"usd": None, "parts": []}


class TestAsicSide:
    def test_one_side_only(self, db, frozen):
        w = seed(db)
        miner1 = seed_asic(db)
        got = overview.overview(db, "asic", linked(db, w.amal), NOW)
        hero = got["hero"]
        assert (hero["month"]["revenue"], hero["month"]["net"]) == (3, -1)
        assert (hero["lifetime"]["revenue"], hero["lifetime"]["net"]) == (8, 2)
        assert hero["lifetime"]["since"] == ASIC_FIRST
        assert (hero["recovery"]["capital"], hero["recovery"]["recovered"]) == (100, 2)
        assert hero["recovery"]["mine"]["capital"] == 100
        assert got["pulse"]["days"][-1]["net"] == -1
        assert got["pulse"]["balance"] == {"usd": None, "parts": []}
        assert [m["key"] for m in got["fleet"]] == [f"device:{miner1.id}"]
        assert got["kpis"]["machines"] == 1 and got["kpis"]["per_day"] is None
        assert got["projections"] == {"day": None, "month": None, "net_day": None, "top": None,
                                      "unpriced": []}
        # A partner with nothing on this side has nothing here, rather than no link.
        badr = overview.overview(db, "asic", linked(db, w.badr), NOW)["hero"]
        assert badr["month"]["mine"] == 0 and badr["recovery"]["mine"] is None

    def test_an_empty_side(self, db, frozen):
        got = overview.overview(db, "asic", None, NOW)
        assert got["hero"]["lifetime"]["since"] is None
        rec = got["hero"]["recovery"]
        assert (rec["capital"], rec["recovered_pct"], rec["days_left"]) == (0, None, None)
        assert got["fleet"] == [] and len(got["pulse"]["days"]) == 7
        assert (got["kpis"]["online"], got["kpis"]["machines"]) == (0, 0)


class TestRoute:
    def test_shape_for_a_viewer_linked_to_a_partner(self, api, frozen):
        logged_in(api, "viewer1", Role.VIEWER)
        with api.session() as s:
            w = seed(s)
            s.scalars(select(User).where(User.username == "viewer1")).one().partner_id = w.amal.id
            s.commit()
        r = api.client.get("/api/overview?kind=gpu")
        assert r.status_code == 200, r.text
        body = r.json()
        assert "E-" not in r.text
        assert set(body) == {"kind", "as_of", "today", "me", "hero", "kpis", "pulse", "fleet",
                             "projections"}
        assert body["kind"] == "gpu" and body["today"] == TODAY.isoformat()
        assert body["me"]["name"] == "Amal"
        assert set(body["hero"]) == {"month", "recovery", "lifetime", "open_due", "open_count"}
        assert set(body["hero"]["month"]) == {"revenue", "electricity", "net", "mine",
                                              "unassigned_net"}
        assert set(body["hero"]["recovery"]) == {"capital", "recovered", "remaining",
                                                 "recovered_pct", "days_left", "avg_daily", "mine"}
        assert set(body["hero"]["lifetime"]) == {"revenue", "electricity", "net", "since", "mine",
                                                 "unassigned_net"}
        assert set(body["kpis"]) == {"per_hour", "per_day", "estimate", "last_24h", "last_7d",
                                     "online", "machines"}
        assert body["kpis"]["estimate"] is True  # the busy Salad machine at its rate now
        assert body["hero"]["month"]["unassigned_net"] == "0.00"
        assert set(body["pulse"]["days"][0]) == {"day", "revenue", "electricity", "net"}
        assert set(body["fleet"][0]) == {"key", "device_id", "name", "source", "state", "per_hour",
                                         "estimate", "since"}
        assert set(body["projections"]) == {"day", "month", "net_day", "top", "unpriced"}
        # Money is a string, counts and ids are numbers.
        assert isinstance(body["hero"]["month"]["net"], str)
        assert isinstance(body["kpis"]["per_hour"], str)
        assert isinstance(body["hero"]["recovery"]["days_left"], int)
        assert isinstance(body["fleet"][0]["device_id"], int)
        page = api.client.get("/api/partners/statement?kind=gpu&preset=this_month").json()
        assert body["hero"]["month"]["mine"] == next(
            p["net"] for p in page["partners"] if p["name"] == "Amal")

    def test_validation_and_login(self, api):
        assert api.client.get("/api/overview").status_code == 401
        logged_in(api, "viewer2", Role.VIEWER)
        assert api.client.get("/api/overview?kind=cpu").status_code == 422
        assert api.client.get("/api/overview?kind=asic").status_code == 200
        assert api.client.get("/api/overview").json()["kind"] == "gpu"


class TestCoins:
    """10 PRL on 11-10 and 10 PRL on 12-10 booked at $1.00 (tests/test_coin_value.py), owned
    3:1 by A and B; then PRL falls to $0.10."""

    def test_the_hero_counts_the_coins_at_their_worth_now(self, db, mined):  # noqa: F811
        from tests.test_coin_value import price

        _rig, _proj, ids, _rows = mined
        price(db, "0.10")
        now = datetime(2026, 12, 15, 9, tzinfo=UTC)
        hero = overview.overview(db, "gpu", User(username="a", partner_id=ids["A"]), now)["hero"]
        assert hero["month"]["revenue"] == D("1.00") and hero["lifetime"]["revenue"] == D("2.00")
        assert hero["month"]["mine"] == D("0.75") and hero["lifetime"]["mine"] == D("1.50")
        assert hero["month"]["unassigned_net"] == hero["lifetime"]["unassigned_net"] == D("0.00")
        rec = hero["recovery"]
        assert (rec["capital"], rec["recovered"]) == (400, D("2.00"))
        assert rec["mine"]["recovered"] == D("1.50")
        b = overview.overview(db, "gpu", User(username="b", partner_id=ids["B"]), now)["hero"]
        assert rec["recovered"] == rec["mine"]["recovered"] + b["recovery"]["mine"]["recovered"]
