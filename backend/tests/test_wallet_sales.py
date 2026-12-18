"""Coins follow their price until sold or paid, then keep what they sold or were paid for
(the owner, 2026-12-15: «خل كل الكروت والبرانج يعتمد على سعر نزول وارتفاع العملة»)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import (
    FxRate,
    IntegrationAccount,
    Partner,
    PlatformSnapshot,
    RevenueRecord,
    WalletSalePart,
)
from app.models.common import RevenueNature, RevenueSource, RevenueStream, Role
from app.services import accounting, distribution, imports, project, wallet_sales, wallet_shares
from app.services import settings as cfg_service
from app.services.audit import AuditContext
from tests.test_accounting import device
from tests.test_auth_api import PW, login, make_user

CTX = AuditContext(request_id="test")


def price(db, code, usd, minutes_ago=5):
    db.add(FxRate(base=code, quote="USD", rate=D(usd), source="test",
                  as_of=datetime.now(UTC) - timedelta(minutes=minutes_ago)))
    db.flush()


def arrive(db, dev, currency, amount, n):
    """Booked at the price on record when it arrived, as the sync does."""
    at = datetime.now(UTC) - timedelta(minutes=30)
    worth = cfg_service.to_usd(db, D(amount), currency, at)
    db.add(RevenueRecord(
        platform_id=imports.platform_id_for(db, "clore"), source_record_id=f"clore-wallet:1:{n}",
        device_id=dev.id, stream=RevenueStream.RENTAL, nature=RevenueNature.ACTUAL,
        source=RevenueSource.PLATFORM_REPORTED, period_start=at - timedelta(minutes=15),
        period_end=at, currency=currency, gross_amount=D(amount), fee_amount=D(0),
        net_amount=D(amount), fx_rate_id=worth[1] if worth else None,
        usd_net_amount=worth[0] if worth else None))
    db.flush()


def reading(db, minutes_ago=0, **balances):
    clore = imports.platform_id_for(db, "clore")
    account = db.scalars(select(IntegrationAccount).where(
        IntegrationAccount.platform_id == clore)).first()
    if account is None:
        account = IntegrationAccount(platform_id=clore, label="Clore", config={})
        db.add(account)
        db.flush()
    db.add(PlatformSnapshot(
        integration_account_id=account.id, endpoint="wallets",
        captured_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        payload={"wallets": [{"name": f"{c}-Blockchain", "balance": b}
                             for c, b in balances.items()]}))
    db.flush()


@pytest.fixture
def world(db):
    """A and B own one rig 3:1. 1000 CLORE arrived at $0.002 (booked $2), and 4 dollars."""
    rig = device(db, name="Rig")
    proj = project.save_project(db, CTX, None, "P", [
        {"name": "A", "amount_usd": "3"}, {"name": "B", "amount_usd": "1"}], [rig.id], [])
    price(db, "CLORE", "0.002", minutes_ago=180)
    arrive(db, rig, "CLORE", "1000", 1)
    arrive(db, rig, "USD", "4", 2)
    today = accounting.business_today(db)
    distribution.recompute_range(db, CTX, today - timedelta(days=1), today)
    reading(db, minutes_ago=20, CLORE=1000, USD=4)
    return rig, proj, {p.name: p.id for p in db.scalars(select(Partner))}


def owed(db, ids):
    view = {p["name"]: p for p in project.overview(db, "gpu")["partners"]}
    return {n: view[n]["balance_usd"].quantize(D("0.0001")) for n in ids}


def test_due_follows_the_price(db, world):
    _rig, _proj, ids = world
    assert owed(db, ids) == {"A": D("4.5000"), "B": D("1.5000")}  # 3:1 of $6
    price(db, "CLORE", "0.003", minutes_ago=5)  # 1000 coins worth $3, not $2: $7
    assert owed(db, ids) == {"A": D("5.2500"), "B": D("1.7500")}
    price(db, "CLORE", "0.001", minutes_ago=1)  # worth $1: $5
    assert owed(db, ids) == {"A": D("3.7500"), "B": D("1.2500")}


def test_holdings_follow_the_price(db, world):
    price(db, "CLORE", "0.003")
    held = wallet_sales.holdings(db)
    a = next(p for p in held["partners"] if p["name"] == "A")
    assert (a["now_usd"], a["book_usd"], a["difference_usd"]) == (D("2.25"), D("1.50"), D("0.75"))
    assert a["coins"] == {"CLORE": D(750)} and a["realised_usd"] == 0
    assert held["prices"] == {"CLORE": {"avg_arrival": D("0.002"), "now": D("0.003")}}
    assert held["totals"] == {"book_usd": D("2.00"), "now_usd": D("3.00"),
                              "difference_usd": D("1.00"), "realised_usd": D("0.00")}


def test_fully_sold_partner_has_realised_only(db, world):
    reading(db, CLORE=0, USD=4)
    wallet_sales.record(db, CTX, D(3), "USD", {"CLORE": D(1000)})
    held = wallet_sales.holdings(db)
    a = next(p for p in held["partners"] if p["name"] == "A")
    assert a["coins"] == {} and a["realised_usd"] == D("0.75")
    assert (a["book_usd"], a["now_usd"], a["difference_usd"]) == (0, 0, 0)
    assert held["prices"] == {}


def sell_half(db):
    """Half the coins (book $1) left the wallet and brought an odd $1.3333: a realised gain of
    $0.3333 split 3:1, which doesn't fall on whole cents."""
    reading(db, CLORE=500, USD=4)
    wallet_sales.record(db, CTX, D("1.3333"), "USD", {"CLORE": D(500)})


def test_every_page_shows_the_same_due(db, world):
    _rig, proj, ids = world
    price(db, "CLORE", "0.003")
    sell_half(db)
    today = accounting.business_today(db)
    data = project.overview(db, "gpu")
    over = {p["name"]: p["balance_usd"] for p in data["partners"]}
    view = {p["name"]: p["balance_usd"] for p in data["projects"][0]["partners"]}
    statement = project.partners_statement(db, "gpu", today.replace(day=1), today)
    stated = {p["name"]: p["owed"] for p in statement["partners"]}
    balances = {p["name"]: p["balance_usd"] for p in distribution.partner_balances(db, today)}
    for name, pid in ids.items():
        due = distribution.owed_by_project(db, pid, "gpu")[proj.id]
        for figure in (view[name], stated[name], balances[name], due):
            assert figure.quantize(D("0.01")) == over[name].quantize(D("0.01"))
    # $6 booked; 500 coins sold for $1.3333 and 500 still held at $0.003: worth $2.8333, not $2
    assert statement["totals"]["owed"] == D("6.83")
    assert sum(p["price_diff"] for p in statement["partners"]) == D("0.83")
    # A past day's position carries no price of today's, and the other side none at all.
    before = distribution.partner_balances(db, today - timedelta(days=1))
    assert all(p["price_diff_usd"] == 0 for p in before)
    assert project.overview(db, "asic")["partners"] == []


def test_the_dashboard_and_the_partners_page_agree_to_the_cent(db, world):
    sell_half(db)
    for usd in ("0.0033333", "0.0027177", "0.0011111"):
        db.query(FxRate).filter(FxRate.source == "test", FxRate.rate != D("0.002")).delete()
        price(db, "CLORE", usd)
        today = accounting.business_today(db)
        over = project.overview(db, "gpu")["partners"]
        stated = project.partners_statement(db, "gpu", today.replace(day=1), today)
        for a, b in zip(over, stated["partners"], strict=True):
            s = a["shown"]
            assert (s["owed"], s["price_diff"]) == (b["owed"], b["price_diff"])
            assert s["owed"] == s["net"] + s["price_diff"] - s["paid"]
            assert abs(s["owed"] - a["balance_usd"]) < D("0.01")  # the exact figure is kept
        assert stated["totals"]["owed"] == sum(p["shown"]["owed"] for p in over)
        # what the sold half brought and the held half's worth, less the $2 booked
        moved = (D("1.3333") + 500 * D(usd) - 2).quantize(D("0.01"))
        assert sum(p["shown"]["price_diff"] for p in over) == moved


def test_a_withdrawal_alone_changes_nothing(db, world):
    _rig, _proj, ids = world
    price(db, "CLORE", "0.003")
    before = owed(db, ids)
    reading(db, CLORE=0, USD=0)
    assert owed(db, ids) == before
    assert wallet_sales.pending(db, wallet_sales.position(db)) == {"CLORE": D(1000), "USD": D(4)}


def test_a_sale_fixes_what_it_brought_and_the_price_no_longer_matters(db, world):
    _rig, _proj, ids = world
    price(db, "CLORE", "0.003")
    reading(db, CLORE=0, USD=4)
    # All 1000 CLORE for $3 (booked $2): due is 6 + 1 split 3:1.
    wallet_sales.record(db, CTX, D(3), "USD", {"CLORE": D(1000)})
    assert owed(db, ids) == {"A": D("5.2500"), "B": D("1.7500")}
    price(db, "CLORE", "9", minutes_ago=1)
    assert owed(db, ids) == {"A": D("5.2500"), "B": D("1.7500")}
    assert wallet_sales.pending(db, wallet_sales.position(db)) == {}
    with pytest.raises(wallet_sales.SaleError):
        wallet_sales.record(db, CTX, D(3), "USD", {"CLORE": D(1000)})


def test_each_withdrawal_is_its_own_entry_and_the_rest_follows_the_price(db, world):
    _rig, _proj, ids = world
    reading(db, minutes_ago=5, CLORE=400, USD=4)  # 600 out
    wallet_sales.record(db, CTX, D("1.5"), "USD", {"CLORE": D(600)})
    # 600 sold for $1.50 (booked $1.20): $6.30; the 400 left are at today's $0.002, their book.
    assert sum(owed(db, ids).values()) == D("6.3000")
    price(db, "CLORE", "0.01", minutes_ago=1)  # the 400 held are worth $4 now, not $0.80
    assert sum(owed(db, ids).values()) == D("9.5000")
    reading(db, CLORE=0, USD=4)
    gone = wallet_sales.pending(db, wallet_sales.position(db))
    assert gone == {"CLORE": D(400)}
    wallet_sales.record(db, CTX, D(1), "USD", gone)
    assert owed(db, ids) == {"A": D("4.8750"), "B": D("1.6250")}


def test_everything_divided_adds_up_to_the_last_digit(db, world):
    reading(db, CLORE=0, USD=0)
    sale = wallet_sales.record(db, CTX, D("6.777"), "USD", {"CLORE": D(1000), "USD": D(4)})
    parts = db.scalars(select(WalletSalePart).where(WalletSalePart.sale_id == sale.id)).all()
    assert sum(p.proceeds_usd for p in parts) == D("6.777")
    assert sum(p.units for p in parts if p.currency == "CLORE") == D(1000)
    assert sum(p.proceeds_usd for p in parts if p.currency == "USD") == D(4)


def test_less_than_the_dollars_alone_is_shared_by_value(db, world):
    reading(db, CLORE=0, USD=0)
    shown = wallet_sales.preview(db, D(3), "USD")  # worth $6 at the market
    assert shown["market_usd"] == D(6)
    assert sum(p["proceeds_usd"] for p in shown["partners"]) == D(3)
    assert db.scalars(select(WalletSalePart)).all() == []  # a preview stores nothing


def test_dinars_are_turned_into_dollars_at_the_stored_rate(db, world):
    reading(db, CLORE=0, USD=0)
    sale = wallet_sales.record(db, CTX, D("2.256"), "BHD", {"CLORE": D(1000), "USD": D(4)})
    assert sale.amount == D("2.256") and sale.currency == "BHD"
    assert sale.usd_amount.quantize(D("0.0001")) == D("6.0000")  # 0.376 to the dollar


def test_a_new_reading_meanwhile_is_refused_rather_than_sold_unseen(db, world):
    reading(db, minutes_ago=1, CLORE=400, USD=4)
    reading(db, CLORE=300, USD=4)
    with pytest.raises(wallet_sales.SaleError, match="read again"):
        wallet_sales.record(db, CTX, D(1), "USD", {"CLORE": D(600)})


def test_only_the_last_entry_can_be_undone_and_then_it_floats_again(db, world):
    _rig, _proj, ids = world
    reading(db, minutes_ago=2, CLORE=400, USD=4)
    first = wallet_sales.record(db, CTX, D("1.5"), "USD", {"CLORE": D(600)})
    reading(db, CLORE=0, USD=4)
    second = wallet_sales.record(db, CTX, D(1), "USD", {"CLORE": D(400)})
    with pytest.raises(wallet_sales.SaleError):
        wallet_sales.undo(db, CTX, first, "x")
    wallet_sales.undo(db, CTX, second, "typo")
    wallet_sales.undo(db, CTX, first, "typo")
    assert owed(db, ids) == {"A": D("4.5000"), "B": D("1.5000")}
    assert wallet_sales.pending(db, wallet_sales.position(db)) == {"CLORE": D(1000)}


def test_a_coin_with_no_price_stays_at_what_it_was_booked_at(db, world):
    rig, _proj, ids = world
    before = owed(db, ids)
    arrive(db, rig, "NEWCOIN", "50", 3)
    assert owed(db, ids) == before
    assert wallet_sales.overview(db, {"CLORE": D(1000), "USD": D(4)})["no_price"] == ["NEWCOIN"]


def test_a_coin_missing_from_a_reading_is_not_taken_as_withdrawn(db, world):
    reading(db, USD=4)  # CLORE not listed at all
    assert wallet_sales.pending(db, wallet_sales.position(db)) == {}


def test_the_cents_shown_add_up_and_each_row_too(db, world):
    reading(db, CLORE=0, USD=0)
    shown = wallet_sales.preview(db, D("6.777"), "USD")
    assert sum(p["proceeds_usd"] for p in shown["partners"]) == D("6.78")
    price(db, "CLORE", "0.0033333")
    rows = wallet_sales.overview(db, {"CLORE": D(1000), "USD": D(0)})["partners"]
    assert sum(r["now_usd"] for r in rows) == D("3.33")
    for r in rows:
        assert r["difference_usd"] == r["now_usd"] - r["book_usd"]


def test_the_split_shown_still_adds_up_to_the_wallet(db, world):
    balances = {"CLORE": D(1000), "USD": D(4)}
    shares = wallet_shares.wallet_shares(db, balances)
    assert sum(p["coins"]["CLORE"] for p in shares["partners"]) == D(1000)
    assert sum(p["now_usd"] for p in wallet_sales.overview(db, balances)["partners"]) == D(2)


def test_paying_a_partner_pays_the_due_and_settles_their_coins(db, world):
    _rig, _proj, ids = world
    price(db, "CLORE", "0.003")
    rows = distribution.settle_partner(db, CTX, ids["A"], "gpu", accounting.business_today(db))
    assert sum(r.amount_usd for r in rows).quantize(D("0.0001")) == D("5.2500")  # 3/4 of $7
    assert owed(db, ids)["A"] == 0
    price(db, "CLORE", "0.009", minutes_ago=1)
    # A was paid at $0.003 a coin: later prices are no longer theirs. B wasn't: theirs moved.
    assert owed(db, ids) == {"A": D("0.0000"), "B": D("3.2500")}


class TestRoutes:
    ACTION = "Action-Words-Long-7"

    def client(self, api_conn):
        from tests.conftest import build_harness

        strict = build_harness(api_conn, require_action_password=True)
        make_user(strict, role=Role.ADMIN)
        csrf = login(strict).json()["csrf_token"]
        put = strict.client.put("/api/control/password", headers={"X-CSRF-Token": csrf},
                                json={"account_password": PW, "new_password": self.ACTION})
        assert put.status_code == 200, put.text
        return strict.client, {"X-CSRF-Token": csrf}

    @pytest.mark.parametrize(("url", "body"), [
        ("/api/wallets/sales", {"amount": "5", "currency": "USD", "expected": {"CLORE": "1"}}),
        ("/api/wallets/sales/1/undo", {"reason": "x"}),
        ("/api/projects/1/move-device", {"device_id": 1, "from_day": "2026-11-17"}),
        ("/api/devices/1/mining-address", {"coin": "prl", "address": "prl1abc", "worker": "w",
                                           "from_day": "2026-11-17"}),
    ])
    def test_each_change_asks_for_the_action_password(self, api_conn, url, body):
        client, headers = self.client(api_conn)
        refused = client.post(url, json=body, headers=headers)
        assert (refused.status_code, refused.json()["detail"]) == (428, "action_password_required")
        # With it, the request reaches the route, where there is nothing to change.
        past = client.post(url, json=body, headers={**headers, "X-Action-Password": self.ACTION})
        assert past.status_code in (404, 422), past.text

    def test_the_wallet_page_carries_the_sales(self, api_conn):
        client, _headers = self.client(api_conn)
        got = client.get("/api/wallets").json()["sales"]
        assert got == {"partners": [], "pending": {}, "no_price": [], "sales": []}
        refused = client.get("/api/wallets/sale-preview?amount=5&currency=USD")
        assert refused.status_code == 422

    def test_the_wallet_page_reads_the_position_once(self, api_conn, monkeypatch):
        """The sales and the holdings come from one reading of who holds what."""
        client, _headers = self.client(api_conn)
        calls = []
        real = wallet_sales.position
        monkeypatch.setattr(wallet_sales, "position", lambda db: calls.append(1) or real(db))
        got = client.get("/api/wallets").json()
        assert "holdings" in got and "sales" in got
        assert len(calls) == 1


def test_many_credits_do_not_mean_many_queries(db, world):
    """Clore pays ~100 small credits a day; reading each one's day must not ask the database
    again every time (the partners, projects and wallet pages took 5 s on the rig)."""
    from sqlalchemy import event

    rig, _proj, _ids = world

    def queries() -> int:
        seen = []
        conn = db.connection()
        listener = lambda *a, **k: seen.append(1)  # noqa: E731
        event.listen(conn, "before_cursor_execute", listener)
        try:
            wallet_shares.arrivals(db)
        finally:
            event.remove(conn, "before_cursor_execute", listener)
        return len(seen)

    few = queries()
    for n in range(3, 203):
        arrive(db, rig, "USD", "0.01", n)
    assert queries() - few < 10


def mined(db, dev, coin, amount):
    """One day's pool reward, booked at the price on record, as the Kryptex sync books it."""
    day = accounting.business_today(db)
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    worth = cfg_service.to_usd(db, D(amount), coin, datetime.now(UTC) - timedelta(minutes=30))
    db.add(RevenueRecord(
        platform_id=imports.platform_id_for(db, "kryptex"),
        source_record_id=f"kryptex:1:reward:{day.isoformat()}", device_id=dev.id,
        stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
        source=RevenueSource.PLATFORM_REPORTED, period_start=start,
        period_end=start + timedelta(days=1), currency=coin, gross_amount=D(amount),
        fee_amount=D(0), net_amount=D(amount), fx_rate_id=worth[1],
        usd_net_amount=worth[0]))
    db.flush()


def test_pearl_from_the_pool_counts_with_the_clore_coins(db, world):
    """The owner, 2026-12-02: the Pearl mined on the pool is each partner's too, by who owned the
    machine that day, with its gain or loss at today's price; it is shown, never sold here."""
    rig, _proj, _ids = world
    price(db, "PRL", "1.60", minutes_ago=120)
    mined(db, rig, "PRL", "2")  # booked at $1.60: $3.20
    price(db, "PRL", "1.75", minutes_ago=1)
    held = wallet_sales.holdings(db)
    a = next(p for p in held["partners"] if p["name"] == "A")
    assert a["coins"]["PRL"] == D("1.5")  # 3:1, as the machine was owned
    assert held["prices"]["PRL"] == {"avg_arrival": D("1.6"), "now": D("1.75")}
    b = next(p for p in held["partners"] if p["name"] == "B")
    assert b["coins"]["PRL"] == D("0.5")
    # its gain at today's price is in the difference: 2 x $0.15 = $0.30, with CLORE unchanged
    assert held["totals"]["difference_usd"] == D("0.30")
    # the Clore wallet's own view and what can be sold stay the wallet's
    assert "PRL" not in wallet_shares.wallet_shares(db, {"CLORE": D(1000)})["received"]
    assert "PRL" not in wallet_sales.pending(db, wallet_sales.position(db))


class TestCountedWhenTheyLeave:
    """The owner, 2026-12-13: «العملات هذي انباعت من زمان ليش للحين موجودة». Coins that left the
    Clore wallet are sold coins, entered by the panel at the price of the moment they left."""

    def test_a_withdrawal_is_entered_at_the_price_when_it_left(self, db, world):
        _rig, _proj, ids = world
        price(db, "CLORE", "0.004", minutes_ago=12)  # the price when they left
        reading(db, minutes_ago=10, CLORE=400, USD=4)  # 600 CLORE left
        price(db, "CLORE", "0.010", minutes_ago=1)  # later moves change nothing
        made = wallet_sales.auto_record(db, CTX)
        assert len(made) == 1
        sale = made[0]
        assert (sale.auto, sale.coin, sale.units, sale.usd_amount) == (
            True, "CLORE", D("600.00000000"), D("2.40000000"))
        held = wallet_sales.holdings(db)
        a = next(p for p in held["partners"] if p["name"] == "A")
        assert a["coins"] == {"CLORE": D(300)}  # 3/4 of the 400 still in the wallet
        # 600 coins booked at $1.20 brought $2.40: $1.20 more, 3:1
        assert a["realised_usd"] == D("0.90")
        assert wallet_sales.auto_record(db, CTX) == []  # once is enough
        assert wallet_sales.pending(db, wallet_sales.position(db)) == {}

    def test_each_withdrawal_at_its_own_moment(self, db, world):
        price(db, "CLORE", "0.002", minutes_ago=16)
        reading(db, minutes_ago=15, CLORE=800, USD=4)  # 200 left
        price(db, "CLORE", "0.005", minutes_ago=6)
        reading(db, minutes_ago=5, CLORE=500, USD=4)  # 300 more
        made = wallet_sales.auto_record(db, CTX)
        assert [(s.units, s.usd_amount) for s in made] == [
            (D("200.00000000"), D("0.40000000")), (D("300.00000000"), D("1.50000000"))]

    def test_the_owner_puts_in_what_it_really_brought(self, db, world):
        price(db, "CLORE", "0.004", minutes_ago=12)
        reading(db, minutes_ago=10, CLORE=0, USD=4)
        sale = wallet_sales.auto_record(db, CTX)[0]
        wallet_sales.set_amount(db, CTX, sale, D("3"), "USD")
        assert sale.auto is False and sale.usd_amount == D("3")
        parts = {p.partner_id: p.proceeds_usd for p in db.scalars(select(WalletSalePart))}
        assert sorted(parts.values()) == [D("0.75"), D("2.25")]
        a = next(p for p in wallet_sales.holdings(db)["partners"] if p["name"] == "A")
        assert a["realised_usd"] == D("0.75")  # $2.25 for coins booked at $1.50


class TestCoinsHeldElsewhere:
    def test_a_sale_of_pearl_by_number_and_each_side_apart(self, db, world):
        rig, _proj, ids = world
        price(db, "PRL", "2", minutes_ago=180)
        mined(db, rig, "PRL", "8")  # booked at $2: $16
        held = wallet_sales.holdings(db, kind="gpu")
        a = next(p for p in held["partners"] if p["name"] == "A")
        assert a["coins"]["PRL"] == D(6)
        assert wallet_sales.holdings(db, kind="asic")["partners"] == []  # no cards' coins there
        with pytest.raises(wallet_sales.SaleError):  # the Clore wallet's coins leave by themselves
            wallet_sales.record_units(db, CTX, "gpu", "CLORE", D(10), D(1), "USD")
        with pytest.raises(wallet_sales.SaleError):
            wallet_sales.record_units(db, CTX, "gpu", "PRL", D(9), D(20), "USD")  # only 8 held
        wallet_sales.record_units(db, CTX, "gpu", "PRL", D(4), D(10), "USD")
        a = next(p for p in wallet_sales.holdings(db, kind="gpu")["partners"] if p["name"] == "A")
        assert a["coins"]["PRL"] == D(3)
        # 4 PRL booked at $8 brought $10: $2 more, 3:1
        assert a["realised_usd"] == D("1.50")


def test_each_side_sees_its_own_sales(db, world):
    price(db, "CLORE", "0.004", minutes_ago=12)
    reading(db, minutes_ago=10, CLORE=400, USD=4)
    wallet_sales.auto_record(db, CTX)
    gpu = wallet_sales.holdings(db, kind="gpu")
    sold = [s for s in gpu["sales"] if "CLORE" in s["coins"]]
    assert len(sold) == 1 and sold[0]["auto"] is True
    assert (sold[0]["coins"], sold[0]["book_usd"], sold[0]["proceeds_usd"]) == (
        {"CLORE": D("600.00000000")}, D("1.20"), D("2.40"))
    assert gpu["outside"] == []  # CLORE is in the wallet: nothing to enter by hand
    assert wallet_sales.holdings(db, kind="asic")["sales"] == []
