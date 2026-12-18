"""The partners page shows cents, and what it shows must add up."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import delete

from app.api import partners as partners_api
from app.models import PartnerAllocation
from app.services import accounting, distribution, dues, overview, project
from app.services.project import _cents_column, _to_cents
from tests.test_accounting import CTX, device
from tests.test_home import pnl

KEYS = ("revenue", "fees", "electricity", "expenses", "net", "paid", "owed", "contributed")


def row(revenue, electricity, net=None, **other):
    base = dict.fromkeys(KEYS, D(0))
    base.update(revenue=D(revenue), electricity=D(electricity),
                **{k: D(v) for k, v in other.items()})
    base["net"] = D(net) if net is not None else base["revenue"] - base["electricity"]
    return base


def test_a_column_rounds_to_its_own_total():
    values = [D("31.955"), D("14.3049"), D("13.1951")]  # 59.4550 in all
    cents = _cents_column(values)
    assert sum(cents) == D("59.46") and all(c == c.quantize(D("0.01")) for c in cents)


def test_negative_values_round_the_same_way():
    cents = _cents_column([D("-1.005"), D("-2.004"), D("0.009")])
    assert sum(cents) == D("-3.00")


def test_the_case_seen_on_the_rig_adds_up_both_ways():
    # Close to the figures seen on 2026-11-15, with made-up sub-cent parts.
    rows = [row("34.6142", "2.6526"), row("16.2207", "1.9204"), row("15.8457", "2.6526"),
            row("0", "0")]
    _to_cents(rows, KEYS)
    for r in rows:
        assert r["net"] == r["revenue"] - r["electricity"]
    assert sum(r["revenue"] for r in rows) - sum(r["electricity"] for r in rows) == sum(
        r["net"] for r in rows)
    assert sum(r["revenue"] for r in rows) == D("66.68")
    assert sum(r["electricity"] for r in rows) == D("7.23")


def test_a_net_that_is_not_just_income_less_costs_keeps_its_own_rounding():
    # A carried loss makes net differ from income less costs; it's rounded on its own.
    rows = [row("10.004", "1", net="5.006"), row("3", "1")]
    _to_cents(rows, KEYS)
    assert rows[0]["net"] == D("5.01") and rows[1]["net"] == D("2.00")


@pytest.mark.integration
def test_with_no_price_change_net_less_paid_is_what_is_due_to_the_cent(db, monkeypatch):
    """Shares of 4:7:4 and an equal part of electricity each round apart, so the shown net (income
    less costs, in cents: 16.34) and the due (net from the start, in cents: 16.35) differed by a
    cent, which only a price-change column could hold. With no price change the net takes it."""
    day = date(2026, 12, 3)
    monkeypatch.setattr(accounting, "business_today", lambda _db: date(2026, 12, 15))
    rig = device(db, "Cents rig")
    project.save_project(db, CTX, None, "Cents", [
        {"name": n, "amount_usd": a} for n, a in (("X", "400"), ("Y", "700"), ("Z", "400"))],
        [rig.id], [])
    db.execute(delete(PartnerAllocation))
    pnl(db, rig, day, mining="35.3912", elec="0.50")
    distribution.distribute_day(db, day, "allocate")
    got = project.partners_statement(db, "gpu", day, date(2026, 12, 15))
    rows = got["partners"]
    assert [r["owed"] for r in rows] == [r["owed"] for r in dues_rows(db)]  # one due everywhere
    for r in rows:
        assert r["net"] - r["paid"] == r["owed"] and r["price_diff"] == 0
        assert r["net"] == r["revenue"] - r["fees"] - r["electricity"] - r["expenses"]
    for key in ("revenue", "electricity", "net", "owed"):
        assert sum(r[key] for r in rows) == got["totals"][key]
    assert got["totals"]["owed"] == D("34.89")
    assert [r["net"] for r in rows] == [D("9.27"), D("16.35"), D("9.27")]
    # The projects page and the dues list give the same due.
    page = {p["id"]: p["shown"] for p in project.overview(db, "gpu")["partners"]}
    for r in rows:
        assert page[r["id"]]["owed"] == r["owed"]
        assert page[r["id"]]["net"] - page[r["id"]]["paid"] == r["owed"]


@pytest.mark.parametrize(("preset", "month"), [("this_month", 12), ("previous_month", 11)])
def test_on_a_month_net_less_paid_is_the_months_due_to_the_cent(db, monkeypatch, preset, month):
    """The partners page on one month (as the overview's month tabs ask it): with no price change
    the shown net is the month's due to the cent in each row, and the net column adds up to the
    side's net rounded, as the hero shows it. Before: 16.34 shown against a due of 16.35."""
    monkeypatch.setattr(accounting, "business_today", lambda _db: date(2026, 12, 15))
    rig = device(db, "Cents rig")
    project.save_project(db, CTX, None, "Cents", [
        {"name": n, "amount_usd": a} for n, a in (("X", "400"), ("Y", "700"), ("Z", "400"))],
        [rig.id], [])
    db.execute(delete(PartnerAllocation))
    for day in (date(2026, 11, 20), date(2026, 12, 3)):
        pnl(db, rig, day, mining="35.3912", elec="0.50")
        distribution.distribute_day(db, day, "allocate")
    got = partners_api.statement(None, db, "gpu", preset=preset)
    rows = got["partners"]
    for r in rows:
        assert D(r["net"]) - D(r["month"]["paid_usd"]) == D(r["owed"]), r
        assert D(r["net"]) == D(r["revenue"]) - D(r["fees"]) - D(r["electricity"]) - D(
            r["expenses"])
    for key in ("revenue", "electricity", "net", "owed"):
        assert sum(D(r[key]) for r in rows) == D(got["totals"][key]), key
    assert [D(r["net"]) for r in rows] == [D("9.27"), D("16.35"), D("9.27")]
    side = overview.side_totals(db, "gpu", date(2026, month, 1),
                                date(2026, month, 30 if month == 11 else 15))
    assert D(got["totals"]["net"]) == side["net"].quantize(D("0.01"))  # nothing unassigned


def dues_rows(db):
    figures = dues._figures(db, "gpu", dues._months("2026-12"),  # noqa: SLF001
                            date(2026, 12, 15))["partners"]
    return [{"owed": figures[pid]["owed"]} for pid in sorted(figures)]
