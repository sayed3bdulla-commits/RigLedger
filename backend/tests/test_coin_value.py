"""Income follows its coin's price until paid or sold (the owner, 2026-12-15: «ماحس يحسب اذا هبطت او
ارتفعت سعر العملة… خل كل الكروت والبرانج يعتمد على سعر نزول وارتفاع العملة»).

A and B own one rig 3:1. It mined 10 PRL on 11-10 and 10 PRL on 12-10, each booked at $1.00.
Business today is 12-15: November has ended, December runs."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select

from app.models import FxRate, Partner, PartnerAllocation, PartnerTransaction, RevenueRecord
from app.models.common import RevenueNature, RevenueSource, RevenueStream
from app.services import (
    accounting,
    coin_value,
    distribution,
    dues,
    exports,
    imports,
    project,
    reports,
    wallet_sales,
)
from tests.test_accounting import CTX, device
from tests.test_home import pnl

pytestmark = pytest.mark.integration

NOV, DEC, TODAY = date(2026, 11, 10), date(2026, 12, 10), date(2026, 12, 15)


def price(db, usd, at=None):
    db.add(FxRate(base="PRL", quote="USD", rate=D(usd), source="test",
                  as_of=at or datetime.now(UTC) - timedelta(minutes=1)))
    db.flush()


def reward(db, rig, day, coins="10", usd="10"):
    """A day's pool reward and the machine's day built from it, then split to its owners."""
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    booked_at = db.scalars(select(FxRate.id).where(FxRate.base == "PRL")
                           .order_by(FxRate.as_of)).first()
    rec = RevenueRecord(
        platform_id=imports.platform_id_for(db, "kryptex"),
        source_record_id=f"kryptex:1:reward:{day.isoformat()}", device_id=rig.id,
        stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
        source=RevenueSource.PLATFORM_REPORTED, period_start=start,
        period_end=start + timedelta(days=1), currency="PRL", gross_amount=D(coins),
        fee_amount=D(0), net_amount=D(coins), fx_rate_id=booked_at, usd_net_amount=D(usd))
    db.add(rec)
    db.flush()
    row = pnl(db, rig, day, mining=usd)
    row.inputs = {"revenue": [{"id": rec.id, "fraction": "1", "gross_usd": usd, "fee_usd": "0",
                               "counted_as": "mining_actual"}]}
    db.flush()
    distribution.distribute_day(db, day, "allocate")
    return row


@pytest.fixture
def mined(db, monkeypatch):
    monkeypatch.setattr(accounting, "business_today", lambda _db: TODAY)
    rig = device(db, "Rig")
    proj = project.save_project(db, CTX, None, "P", [
        {"name": "A", "amount_usd": "300"}, {"name": "B", "amount_usd": "100"}], [rig.id], [])
    db.execute(delete(PartnerAllocation))
    price(db, "1.00", datetime(2026, 11, 1, tzinfo=UTC))
    rows = [reward(db, rig, NOV), reward(db, rig, DEC)]
    ids = {n: db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "AB"}
    return rig, proj, ids, rows


def months(db, pid):
    return {k: (r["status"], r["due_usd"], r["lines"])
            for k, r in dues.partner_months(db, "gpu")[pid].items()}


def owed(db):
    view = {p["name"]: p for p in project.overview(db, "gpu")["partners"]}
    return {n: view[n]["balance_usd"].quantize(D("0.01")) for n in "AB"}


def test_what_is_owed_follows_the_price(db, mined):
    _rig, _proj, ids, _rows = mined
    assert owed(db) == {"A": D("15.00"), "B": D("5.00")}  # $20 booked, 3:1
    price(db, "1.50")  # 20 PRL worth $30
    assert owed(db) == {"A": D("22.50"), "B": D("7.50")}
    a = months(db, ids["A"])
    assert a["2026-11"][1] == D("11.25") and a["2026-12"][1] == D("11.25")
    nov = dues.partner_months(db, "gpu")[ids["A"]]["2026-11"]
    assert (nov["net_usd"], nov["price_diff_usd"]) == (D("7.50"), D("3.75"))
    price(db, "0.50")  # worth $10
    assert owed(db) == {"A": D("7.50"), "B": D("2.50")}


def test_a_paid_month_keeps_the_prices_it_was_paid_at(db, mined):
    _rig, _proj, ids, _rows = mined
    price(db, "1.50")
    dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11")
    kept = db.scalars(select(PartnerTransaction.month_prices)).first()
    assert D(kept["prices"]["PRL"]) == D("1.5") and kept["sale"] == 0
    price(db, "2.00")
    a = months(db, ids["A"])
    assert a["2026-11"][:2] == ("paid", D("11.25"))  # as it was paid, at $1.50
    assert a["2026-12"][1] == D("15.00") and a["2026-12"][2] == []  # no late line
    b = months(db, ids["B"])
    assert (b["2026-11"][1], b["2026-12"][1]) == (D("5.00"), D("5.00"))  # B's still move
    assert owed(db) == {"A": D("15.00"), "B": D("10.00")}
    # Undone, the month follows the price again.
    row = db.scalars(select(PartnerTransaction)).first()
    distribution.undo_transaction(db, CTX, row, "typo")
    assert months(db, ids["A"])["2026-11"][1] == D("15.00")


def test_paying_everything_settles_every_coin_up_to_that_day(db, mined):
    _rig, _proj, ids, _rows = mined
    price(db, "1.50")
    distribution.settle_partner(db, CTX, ids["A"], "gpu", TODAY)
    price(db, "3.00")
    assert owed(db) == {"A": D("0.00"), "B": D("15.00")}


def test_the_oldest_coins_are_sold_first(db, mined):
    _rig, _proj, ids, _rows = mined
    price(db, "1.50")
    wallet_sales.record_units(db, CTX, "gpu", "PRL", D(10), D(12), "USD")  # November's coins
    book = coin_value.ledger(db)
    assert book.unit_values("PRL") == {NOV: D("1.2"), DEC: D("1.5")}
    a = months(db, ids["A"])
    assert (a["2026-11"][1], a["2026-12"][1]) == (D("9.00"), D("11.25"))
    price(db, "1.00")  # only December's coins are still held
    assert owed(db) == {"A": D("16.50"), "B": D("5.50")}  # $12 + $10, 3:1


def test_what_was_settled_or_sold_before_the_rule_stays_as_it_was(db, mined):
    """Migration 0041 marks earlier sales `old_rule` and earlier settling presses «before»."""
    _rig, _proj, ids, _rows = mined
    sale = wallet_sales.record_units(db, CTX, "gpu", "PRL", D(10), D(12), "USD")
    sale.old_rule = True
    dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11")
    for row in db.scalars(select(PartnerTransaction)):
        row.month_prices, row.month_due_usd = {"before": True}, D("7.50")
    db.flush()
    price(db, "1.50")
    a = months(db, ids["A"])
    # November was paid at its book; its coins don't move. The old sale's $2 above its book
    # stays on December, the month it was entered; December's 10 PRL held follow the price.
    assert a["2026-11"][:3] == ("paid", D("7.50"), [])
    assert a["2026-12"][1] == D("12.75")  # 3/4 of ($10 + $2 + $5)
    b = months(db, ids["B"])
    assert (b["2026-11"][1], b["2026-12"][1]) == (D("2.50"), D("4.25"))


def test_each_machine_day_shows_its_coins_at_todays_worth(db, mined):
    _rig, _proj, _ids, (nov, dec) = mined
    price(db, "1.50")
    assert (nov.mining_value, nov.net_value) == (D("15.00"), D("15.00"))
    assert nov.mining_revenue_actual == D("10")  # the book is untouched
    assert nov.coin_delta.coins == {"PRL": D("10")}
    wallet_sales.record_units(db, CTX, "gpu", "PRL", D(10), D(12), "USD")
    assert (nov.mining_value, dec.mining_value) == (D("12.0"), D("15.00"))



def test_the_reports_show_the_coins_at_their_worth_today(db, mined):
    """The owner's screenshot: the period's mining total didn't move with the Pearl price."""
    _rig, _proj, ids, _rows = mined
    price(db, "1.50")
    rep = reports.daily_rows(db, NOV, TODAY, kind="gpu")
    totals = rep["totals"]
    assert (totals["mining_revenue_actual"], totals["net_profit_actual"]) == (D(30), D(30))
    assert totals["coin_change"] == D(10)  # 20 PRL booked at $1, worth $1.50 now
    assert totals["coins"] == {"PRL": D(20)} and rep["coin_prices"] == {"PRL": D("1.5")}
    assert {k: v.quantize(D("0.01")) for k, v in totals["partners"].items()} == {
        ids["A"]: D("22.50"), ids["B"]: D("7.50")}
    assert totals["partner_parts"][ids["A"]]["revenue"].quantize(D("0.01")) == D("22.50")
    shares = {s["partner_id"]: s["net_usd"].quantize(D("0.01")) for s in rep["by_project"]}
    assert shares == {ids["A"]: D("22.50"), ids["B"]: D("7.50")}
    assert sum(m["mining_revenue_actual"] for m in rep["machines"]) == D(30)
    flow = project.overview(db, "gpu")["all_time"]
    assert (flow["mining"], flow["coin_change"]) == (D(30), D(10))
    # the day's own breakdown agrees with its row
    day = reports.day_detail(db, NOV, "gpu")
    assert [(d["mining_revenue_actual"], d["coin_change"]) for d in day["devices"]] == [
        (D(15), D(5))]


def test_the_export_says_the_income_is_at_todays_worth(db, mined):
    price(db, "1.50")
    rep = reports.daily_rows(db, NOV, TODAY, kind="gpu")
    head = exports.to_csv(rep, "ar").decode("utf-8-sig").splitlines()[0]
    assert "فرق سعر العملة" in head and "بقيمة العملة اليوم" in head
