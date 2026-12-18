"""The overview's hero and the partners page agree to the cent (R4-L). Seen on the owner's panel:
hero month net 44.90 against a table total of 43.70, hero «غير موزّع» 20.53 against the table's
20.57, and a total income that left out the income reaching no partner.

Causes: the hero counts the coins at their worth now and the partners' price change with it, the
table's net column does not (`price_diff`); the hero took what reaches no partner from every digit
of the partners' allocations, the table shows them in cents; and the table's totals were the
partners' only. Now the statement carries the side's own figures (`side`, the totals row, which is
the hero's), the partners' coins' change of worth (`price_diff`) and the rest (`unassigned`), so
that column by column partners + unassigned (+ price_diff on income and net) = side, and
side income - fees - electricity - expenses = side net.

The world (tests/test_coin_value.py): A and B own a rig 3:1; it mined 10 PRL on 11-10 and on 12-10
booked at $1.00, PRL is now $0.80. Added: income with electricity and fees on 12-12, a machine in no
project (its income reaches nobody), a shared-pool expense of a project nobody has funded, the
monthly platform and withdrawal fee, A's November paid and then a late reward on November."""

from datetime import date
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.core.timeutil import utcnow
from app.models import DailyDevicePnl, User
from app.models.common import Role
from app.services import distribution, dues, overview, project, reports
from tests.test_accounting import CTX, device
from tests.test_auth_api import logged_in
from tests.test_coin_value import TODAY, mined, price  # noqa: F401 - mined is a fixture
from tests.test_home import pnl, pool_expense

pytestmark = pytest.mark.integration

CENT = D("0.01")
COLUMNS = ("revenue", "fees", "electricity", "expenses", "net")


@pytest.fixture
def today(monkeypatch):
    from app.services import accounting

    monkeypatch.setattr(accounting, "business_today", lambda _db: TODAY)


def world(db, mined):  # noqa: F811
    rig, _proj, ids, _rows = mined
    price(db, "0.80")
    pnl(db, rig, date(2026, 12, 12), rental="7.333", fees="0.733", elec="1.371", kwh_m="13.7")
    nobody = device(db, "RTX 4080")  # in no project: what it makes reaches no partner
    pnl(db, nobody, date(2026, 12, 11), rental="3.337", elec="0.712", kwh_m="7.1")
    pool_expense(db, "gpu", date(2026, 12, 13), "0.45")
    for day in (date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)):
        distribution.distribute_day(db, day, "allocate")
    dues.pay_month(db, CTX, "gpu", ids["A"], "2026-11")
    pnl(db, rig, date(2026, 11, 29), mining="1.111")  # a late reward on paid November
    distribution.distribute_day(db, date(2026, 11, 29), "allocate")
    dues.ensure_fees(db, CTX, "gpu")
    return ids


def statement(db, preset):
    first, last = reports.resolve_period(db, preset, None, None)
    out = project.partners_statement(db, "gpu", first, last)
    if preset == "this_month":
        dues.month_view(db, "gpu", dues.month_key(first), out)
    return out


def adds_up(st):
    side, totals, unassigned, moved = st["side"], st["totals"], st["unassigned"], st["price_diff"]
    assert side["revenue"] - side["fees"] - side["electricity"] - side["expenses"] == side["net"]
    for k in COLUMNS:
        assert totals[k] + unassigned[k] + (moved if k in ("revenue", "net") else 0) == side[k], k
    for v in (*side.values(), *unassigned.values(), moved):
        assert v == v.quantize(CENT)


def test_the_hero_and_the_partners_page_agree_to_the_cent(db, mined, with_fee):  # noqa: F811
    ids = world(db, mined)
    hero = overview.overview(db, "gpu", User(username="a", partner_id=ids["A"]),
                             utcnow())["hero"]
    for preset, figures in (("this_month", hero["month"]), ("all", hero["lifetime"])):
        st = statement(db, preset)
        adds_up(st)
        for k in ("revenue", "electricity", "net"):
            assert st["side"][k] == figures[k].quantize(CENT, ROUND_HALF_UP), (preset, k)
        assert st["unassigned"]["net"] == figures["unassigned_net"], preset
        # Every ingredient is there.
        assert st["price_diff"] != 0 and st["unassigned"]["net"] != 0
        assert st["unassigned"]["revenue"] != 0  # the 4080's income is in the totals row
    month = statement(db, "this_month")
    assert month["price_diff"] == D("-2.00")  # December's 10 PRL, $1.00 -> $0.80
    adjust = month["month"]["adjustments"]
    assert adjust["fee"] < 0 and adjust["late"] != 0
    # The partners' own figures did not move: their rows are what they were.
    a = next(p for p in month["partners"] if p["id"] == ids["A"])
    assert hero["month"]["mine"] == a["net"] + D("-1.50")  # A's 3/4 of the price change


def test_the_route_carries_the_reconciliation(api, monkeypatch):
    from app.services import accounting

    monkeypatch.setattr(accounting, "business_today", lambda _db: TODAY)
    logged_in(api, "viewer7", Role.VIEWER)
    with api.session() as s:
        rig = device(s, "Rig")
        pnl(s, rig, date(2026, 12, 12), rental="2.505", elec="0.335")
        s.commit()
    body = api.client.get("/api/partners/statement?kind=gpu&preset=this_month").json()
    assert set(body["side"]) == set(COLUMNS) == set(body["unassigned"])
    # Half a cent goes up, as the pages show money: 2.505 -> 2.51, 2.17.
    assert body["side"]["net"] == "2.17" == body["unassigned"]["net"]
    assert body["price_diff"] == "0.00"
    # Nothing reached a partner: the whole side is the unassigned row.
    assert body["side"]["revenue"] == "2.51" == body["unassigned"]["revenue"]
    assert body["partners"] == []


def test_no_rows_no_difference(db, mined):  # noqa: F811
    db.execute(DailyDevicePnl.__table__.delete())
    st = statement(db, "all")
    assert st["side"] == dict.fromkeys(COLUMNS, D("0.00"))
    assert db.scalar(select(DailyDevicePnl.id)) is None


class TestNoPhantomCents:
    """Seen on the demo (2026-12-18): every earning project funded, no expenses, yet unassigned
    {revenue 0.01, electricity -0.01} and expenses -0.01: the side rounded half up, the partners'
    column half even and split by largest remainder. Those were cents, not money."""

    def funded(self, db, rental="2.505", elec="0.335", day=date(2026, 12, 12)):
        rig = device(db, "Rig")
        project.save_project(db, CTX, None, "P", [{"name": "X", "amount_usd": "1"},
                                                  {"name": "Y", "amount_usd": "1"},
                                                  {"name": "W", "amount_usd": "1"}],
                             [rig.id], [])
        db.execute(DailyDevicePnl.__table__.delete())
        pnl(db, rig, day, rental=rental, elec=elec, kwh_m="3")
        distribution.distribute_day(db, day, "allocate")
        return rig

    @pytest.mark.parametrize(("rental", "elec"), [("2.505", "0.335"), ("119.545", "36.255"),
                                                  ("7.001", "1.999"), ("10", "3.335")])
    def test_all_funded_leaves_nothing_unassigned(self, db, today, rental, elec):
        self.funded(db, rental, elec)
        for preset in ("this_month", "all"):
            st = statement(db, preset)
            adds_up(st)
            assert st["unassigned"] == dict.fromkeys(COLUMNS, D("0.00")), (preset, st["side"])
            assert st["side"]["expenses"] == 0
            for k in ("revenue", "electricity", "net"):
                assert st["side"][k] == st["totals"][k]
        hero = overview.overview(db, "gpu", None, utcnow())["hero"]
        month = statement(db, "this_month")
        for k in ("revenue", "electricity", "net"):
            assert hero["month"][k] == month["side"][k]
        assert hero["month"]["unassigned_net"] == 0

    def test_real_unassigned_money_keeps_its_cents_and_the_side_has_no_phantom_expense(
            self, db, today):
        self.funded(db)
        nobody = device(db, "RTX 4080")  # in no project
        pnl(db, nobody, date(2026, 12, 12), rental="1.333", elec="0.111")
        distribution.distribute_day(db, date(2026, 12, 12), "allocate")
        st = statement(db, "this_month")
        adds_up(st)
        assert st["side"]["expenses"] == 0 and st["unassigned"]["expenses"] == 0
        assert st["unassigned"]["fees"] == 0
        assert abs(st["unassigned"]["revenue"] - D("1.33")) <= CENT
        assert abs(st["unassigned"]["net"] - D("1.22")) <= CENT
