"""Connectors and sync, against fixtures shaped from the published docs; no live calls.

Covers GPU.md §18 items 7 (rental duration, no duplicates), 9 (API outage and recovery),
10 (the hourly pass) and 13 (mining rewards and payouts not counted twice).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import func, select

from app.core.timeutil import utcnow
from app.integrations import clore as clore_api
from app.integrations import kryptex as kryptex_api
from app.integrations.base import IntegrationError, make_client
from app.models import (
    Alert,
    Contribution,
    DailyDevicePnl,
    Device,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    Expense,
    FxRate,
    IntegrationAccount,
    Payout,
    Platform,
    PlatformSnapshot,
    Rental,
    RevenueRecord,
    SyncRun,
    TelemetryReading,
)
from app.models.common import (
    AlertKind,
    AssetKind,
    DeviceType,
    ExpenseAllocation,
    ExpenseCategory,
    IntegrationStatus,
    OperatingState,
    OwnershipMethod,
    PlatformRole,
    RentalStatus,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    Role,
    SyncStatus,
)
from app.services import imports, sync
from tests.test_accounting import device, rate
from tests.test_auth_api import PW
from tests.test_auth_api import logged_in as login_as

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
KEY = "secret-test-key-do-not-log"
pytestmark = pytest.mark.integration


class Fake:
    """Route table for httpx.MockTransport, by URL path; records calls."""

    def __init__(self):
        self.calls = []
        self.servers = []
        self.config = {"code": 0, "config": {"tenants": []}}
        self.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 120.5}]}
        self.down = False
        self.clore_code = 0
        self.rewards = [{"date": "2026-10-29", "reward": 0.5}]
        self.pool_info = {"net_hashrate": 1e15, "block_time": 13, "block_reward": 2, "fee": 0.01}
        self.payouts = {
            "count": 1,
            "next": None,
            "results": [{"date": 1793300000, "received": 0.4, "txid": "tx-1", "status": "paid"}],
        }
        self.workers = {
            "results": [
                {
                    "worker": "rig1",
                    "scheme": "pps",
                    "hashrate": 1000.0,
                    "shares": 5,
                    "last_share": NOW.timestamp() - 60,
                }
            ]
        }
        self.kryptex_block = None
        self.balance = {
            "total": 0.1,
            "threshold": 1,
            "reached_pct": 10,
            "unconfirmed": 0,
            "confirmed": 0.1,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.url.host, path, dict(request.headers)))
        if self.down:
            return httpx.Response(503, text="down")
        if request.url.host == "api.coingecko.com":
            if "market_chart" in path:
                return httpx.Response(
                    200,
                    json={
                        "prices": [
                            [int((NOW - timedelta(days=d)).timestamp() * 1000), 2.0]
                            for d in range(32, 0, -1)
                        ]
                    },
                )
            return httpx.Response(
                200, json={"clore-ai": {"usd": 0.01}, "ethereum-classic": {"usd": 2.0}}
            )
        if request.url.host == "api.clore.ai":
            if self.clore_code:
                return httpx.Response(401, json={"code": self.clore_code})
            if path.endswith("my_servers"):
                return httpx.Response(200, json={"code": 0, "servers": self.servers})
            if path.endswith("server_config"):
                return httpx.Response(200, json=self.config)
            return httpx.Response(200, json=self.wallets)
        if self.kryptex_block:
            return self.kryptex_block
        if "/balance/" in path:
            return httpx.Response(
                200,
                json=self.balance,
            )
        if "/reward-chart/" in path:
            return httpx.Response(200, json=self.rewards)
        if path.endswith("/pool/info"):
            return httpx.Response(200, json=self.pool_info)
        if "/payouts/" in path:
            return httpx.Response(200, json=self.payouts)
        if "/workers/" in path:
            return httpx.Response(200, json=self.workers)
        return httpx.Response(404, json={"detail": "not found"})


class Client:
    """A logged-in user: sends the CSRF header with every write."""

    def __init__(self, api, role):
        self.http, self.csrf = api.client, login_as(api, role=role)

    def get(self, url):
        return self.http.get(url)

    def post(self, url, **kw):
        return self.http.post(url, headers={"X-CSRF-Token": self.csrf}, **kw)


def logged_in(api, role):
    return Client(api, role)


ACTION_PASSWORD = "a-long-action-password-1"  # noqa: S105


def set_action_password(client):
    response = client.http.put(
        "/api/control/password",
        json={"account_password": PW, "new_password": ACTION_PASSWORD},
        headers={"X-CSRF-Token": client.csrf},
    )
    assert response.status_code == 200, response.text


def rented(price=240.0, ends=None):
    return {
        "name": "srv-1",
        "online": True,
        "rental_state": "full",
        "rented_gpus": 1,
        "total_gpus": 1,
        "pricing": {"CLORE-Blockchain": 300},
        "remaining_time": int((ends or NOW + timedelta(days=1)).timestamp() * 1000),
    }


def tenant(price=240.0, ends=None):
    return {
        "code": 0,
        "config": {
            "tenants": [
                {
                    "rental_type": 2,
                    "currency": "CLORE-Blockchain",
                    "price": price,
                    "gpu_count": 1,
                    "remaining_time": int((ends or NOW + timedelta(days=1)).timestamp() * 1000),
                }
            ]
        },
    }


def idle():
    return {
        "name": "srv-1",
        "online": True,
        "rental_state": "none",
        "pricing": {"CLORE-Blockchain": 300},
    }


def settings(**kw):
    from app.core.config import Settings

    kw = {"market_enabled": False, **kw}
    return Settings(_env_file=None, app_env="test", clore_api_key=KEY, **kw)


def run(db, fake, at=NOW, cfg=None, **kw):
    return sync.run_pass(
        db,
        cfg or settings(),
        transport=httpx.MockTransport(fake),
        now=at,
        sleep=lambda _s: None,
        **kw,
    )


def clore_account(db):
    pid = db.scalar(select(Platform.id).where(Platform.code == "clore"))
    return db.scalars(select(IntegrationAccount).where(IntegrationAccount.platform_id == pid)).one()


def kryptex_cfg(**kw):
    return settings(kryptex_addresses="etc:0xABC", **kw)


def kryptex_account(db):
    pid = db.scalar(select(Platform.id).where(Platform.code == "kryptex"))
    return db.scalars(select(IntegrationAccount).where(IntegrationAccount.platform_id == pid)).one()


def link(db, dev, account, external, role):
    db.add(
        DevicePlatformLink(
            device_id=dev.id,
            integration_account_id=account.id,
            role=role,
            external_id=external,
            active_from=date(2026, 1, 1),
        )
    )
    db.flush()


class TestParsing:
    def test_clore_prices_stay_per_day_and_currency_is_normalised(self):
        s = clore_api.parse_server(rented(), tenant())
        assert s.is_rented and s.price_per_day == {"CLORE": "300"}
        assert s.tenants[0].currency == "CLORE" and s.tenants[0].price_per_day == D("240.0")

    def test_clore_key_refusal_is_final_and_not_logged(self):
        fake = Fake()
        fake.clore_code = 3
        client = clore_api.CloreClient(make_client(httpx.MockTransport(fake)), KEY, lambda _s: None)
        with pytest.raises(IntegrationError) as exc:
            client.my_servers()
        assert exc.value.kind == "auth" and KEY not in str(exc.value)
        assert len(fake.calls) == 1

    def test_clore_rate_limit_is_waited_out(self):
        answers = [{"code": 5}, {"code": 0, "servers": []}]
        waits = []
        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json=answers.pop(0)))
        client = clore_api.CloreClient(make_client(transport), KEY, waits.append)
        assert client.my_servers()["servers"] == [] and waits

    def test_outage_is_retried_then_reported(self):
        fake = Fake()
        fake.down = True
        client = clore_api.CloreClient(make_client(httpx.MockTransport(fake)), KEY, lambda _s: None)
        with pytest.raises(IntegrationError) as exc:
            client.my_servers()
        assert exc.value.kind == "unavailable" and len(fake.calls) == 3

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(
                403, text="<html>CrowdSec</html>", headers={"content-type": "text/html"}
            ),
            httpx.Response(403, json={"detail": "You do not have permission"}),
        ],
    )
    def test_kryptex_refusal_stops_at_the_first_call(self, response):
        calls = []

        def handler(_r):
            calls.append(1)
            return response

        client = kryptex_api.KryptexClient(
            make_client(httpx.MockTransport(handler)), "etc", "krx", lambda _s: None
        )
        with pytest.raises(IntegrationError) as exc:
            client.balance()
        assert exc.value.kind == "blocked" and len(calls) == 1


class TestClorePass:
    def test_rental_lifecycle_hours_and_estimate(self, db):
        dev = device(db)
        rate(db, dev, rental_fee_percent=D("10"))
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake)
        r = db.scalars(select(Rental)).one()
        assert r.device_id == dev.id and r.status is RentalStatus.ACTIVE
        assert r.started_at == NOW and r.price_period.value == "day"

        run(db, fake, NOW + timedelta(hours=1))
        est = db.scalars(
            select(RevenueRecord).where(RevenueRecord.nature == RevenueNature.ESTIMATE)
        ).one()
        # 240 per day for 1 hour = 10, less 10% fee. Estimate only.
        assert est.nature is RevenueNature.ESTIMATE and est.gross_amount == D(10)
        assert est.net_amount == D(9) and est.usd_net_amount == D("0.09")

        fake.servers = [idle()]
        run(db, fake, NOW + timedelta(hours=2))
        r = db.scalars(select(Rental)).one()
        assert r.status is RentalStatus.COMPLETED and r.ended_at == NOW + timedelta(hours=1)
        pnl = db.scalars(
            select(DailyDevicePnl).where(
                DailyDevicePnl.device_id == dev.id, DailyDevicePnl.day == NOW.date()
            )
        ).one()
        # The only money that arrived is what the wallet already held: 120.5 at $0.01.
        assert pnl.rental_hours == D("1.0000") and pnl.rental_revenue_actual == D("1.205")
        assert pnl.rental_revenue_estimate > 0

    def test_a_rental_estimate_that_rounds_awkwardly_is_stored(self, db):
        """The figures from the rig's log: $3.80 a day, 10% fee, these two moments."""
        dev = device(db)
        rate(db, dev, rental_fee_percent=D("10"))
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake)
        rental = db.scalars(select(Rental)).one()
        rental.currency, rental.price = "USD", D("3.8")
        start = datetime(2026, 10, 31, 16, 15, 51, 970262, tzinfo=UTC)
        now = datetime(2026, 10, 31, 16, 21, 58, 605115, tzinfo=UTC)
        assert sync._estimate_revenue(db, clore_account(db), rental, dev.id, start, now, None)
        db.flush()
        est = db.scalars(select(RevenueRecord).order_by(RevenueRecord.id.desc())).first()
        db.refresh(est)
        assert est.net_amount == est.gross_amount - est.fee_amount
        assert est.gross_amount == D("0.016125143997685185")
        assert est.usd_net_amount == D("0.01451263")

    def test_a_row_the_database_refuses_fails_that_account_only(self, db, monkeypatch):
        def refuse(session, account, *_a, **_k):
            session.add(
                RevenueRecord(
                    platform_id=account.platform_id,
                    integration_account_id=account.id,
                    source_record_id="bad",
                    stream=RevenueStream.RENTAL,
                    nature=RevenueNature.ESTIMATE,
                    source=RevenueSource.RENTAL_SNAPSHOT_ESTIMATE,
                    period_start=NOW,
                    period_end=NOW,
                    currency="USD",
                    gross_amount=D(2),
                    fee_amount=D(0),
                    net_amount=D(1),
                )
            )
            session.flush()

        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        monkeypatch.setattr(sync, "sync_clore", refuse)
        run(db, fake)
        account = clore_account(db)
        assert account.status is IntegrationStatus.ERROR
        assert "net_is_gross_minus_fee" in account.last_error
        assert not db.scalars(select(RevenueRecord)).first()  # and the session is still usable

    def test_running_twice_at_the_same_time_adds_nothing_new_to_rentals(self, db):
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake)
        run(db, fake, NOW + timedelta(hours=1))
        assert db.scalar(select(func.count()).select_from(Rental)) == 1

    def test_announced_end_used_when_it_falls_in_the_gap(self, db):
        fake = Fake()
        ends = NOW + timedelta(minutes=90)
        fake.servers, fake.config = [rented(ends=ends)], tenant(ends=ends)
        run(db, fake)
        run(db, fake, NOW + timedelta(hours=1))
        fake.servers = [idle()]
        run(db, fake, NOW + timedelta(hours=2))
        assert db.scalars(select(Rental)).one().ended_at == ends

    def test_price_drift_stays_one_contract(self, db):
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant(2251.59)
        run(db, fake)
        fake.config = tenant(2251.82)
        run(db, fake, NOW + timedelta(hours=1))
        row = db.scalars(select(Rental)).one()
        assert row.status is RentalStatus.ACTIVE and row.price == D("2251.82")

    def test_fragments_from_the_old_behaviour_are_joined(self, db):
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant(100.0)
        run(db, fake)
        first = db.scalars(select(Rental)).one()
        pid, account_id = first.platform_id, first.integration_account_id
        first.ended_at, first.status = NOW, RentalStatus.COMPLETED
        db.add(
            Rental(
                platform_id=pid,
                integration_account_id=account_id,
                source_record_id="split",
                device_id=first.device_id,
                external_server_id="srv-1",
                started_at=NOW,
                rental_type=first.rental_type,
                status=RentalStatus.ACTIVE,
                evidence=first.evidence,
                currency="CLORE",
                price=D(100),
                price_period=first.price_period,
                gpu_count=1,
                last_seen_at=NOW,
            )
        )
        db.flush()
        run(db, fake, NOW + timedelta(hours=1))
        row = db.scalars(select(Rental)).one()
        assert row.started_at == NOW and row.status is RentalStatus.ACTIVE

    def test_pieces_one_sync_apart_become_one_rental_with_real_hours(self, db):
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant(100.0)
        run(db, fake)
        first = db.scalars(select(Rental)).one()
        first.ended_at, first.status = NOW, RentalStatus.COMPLETED
        later = NOW + timedelta(hours=1)
        db.add(
            Rental(
                platform_id=first.platform_id,
                integration_account_id=first.integration_account_id,
                source_record_id="split",
                device_id=first.device_id,
                external_server_id="srv-1",
                started_at=later,
                ended_at=later,
                rental_type=first.rental_type,
                status=RentalStatus.COMPLETED,
                evidence=first.evidence,
                currency="CLORE",
                price=D(100),
                price_period=first.price_period,
                gpu_count=1,
                last_seen_at=later,
            )
        )
        db.flush()
        fake.servers = [idle()]
        run(db, fake, later + timedelta(hours=1))
        row = db.scalars(select(Rental)).one()
        assert row.started_at == NOW and row.ended_at == later

    def test_a_server_seen_free_between_two_rentals_keeps_them_apart(self, db):
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant(100.0)
        run(db, fake)
        fake.servers = [idle()]
        run(db, fake, NOW + timedelta(minutes=30))
        fake.servers = [rented()]
        run(db, fake, NOW + timedelta(hours=1))
        run(db, fake, NOW + timedelta(minutes=90))
        assert db.scalar(select(func.count()).select_from(Rental)) == 2

    def test_a_second_server_gets_its_own_device(self, db):
        fake = Fake()
        fake.servers = [{**idle(), "name": "one", "specs": {"gpu": "1x RTX 3090"}}]
        run(db, fake)
        fake.servers.append({**idle(), "name": "two", "specs": {"gpu": "1x RTX 3090"}})
        run(db, fake, NOW + timedelta(hours=1))
        names = sorted(db.scalars(select(Device.name)))
        assert names == ["RTX 3090 1x", "RTX 3090 1x #2"]  # one name for each card, numbered

    def test_raw_payload_and_run_are_recorded_without_the_key(self, db):
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        snaps = db.scalars(select(PlatformSnapshot)).all()
        assert {s.endpoint for s in snaps} == {"my_servers", "wallets"}
        assert KEY not in str([s.payload for s in snaps])
        assert any(h.get("auth") == KEY for host, _p, h in fake.calls if host == "api.clore.ai")
        assert db.scalars(select(SyncRun)).one().status is SyncStatus.SUCCESS

    def test_offline_host_is_a_problem_not_a_rental(self, db):
        dev = device(db)
        fake = Fake()
        fake.servers = [{**idle(), "online": False}]
        run(db, fake)
        snap = db.scalars(
            select(DeviceStatusSnapshot).where(DeviceStatusSnapshot.device_id == dev.id)
        ).one()
        assert snap.state is OperatingState.STOPPED and snap.online is False

    def test_first_server_creates_and_links_its_device(self, db):
        fake = Fake()
        fake.servers, fake.config = [{**rented(), "specs": {"gpu": "1x NVIDIA RTX 3090"}}], tenant()
        run(db, fake)
        dev = db.scalars(select(Device)).one()
        assert dev.name == "RTX 3090 1x"  # named the panel's one way
        assert db.scalars(select(Rental)).one().device_id == dev.id
        run(db, fake, NOW + timedelta(hours=1))
        assert db.scalar(select(func.count()).select_from(Device)) == 1
        assert db.scalar(select(func.count()).select_from(DevicePlatformLink)) == 1

    def test_several_devices_wait_for_the_user(self, db):
        device(db, name="A")
        device(db, name="B")
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        assert db.scalar(select(func.count()).select_from(DevicePlatformLink)) == 0

    def test_an_ended_link_isnt_recreated(self, db):
        device(db)
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        row = db.scalars(select(DevicePlatformLink)).one()
        row.active_to = row.active_from
        db.flush()
        run(db, fake, NOW + timedelta(hours=1))
        assert db.scalar(select(func.count()).select_from(DevicePlatformLink)) == 1


class TestWalletRevenue:
    def setup_rig(self, db):
        dev = device(db)
        rate(db, dev)
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        return dev, fake

    def credits(self, db):
        return db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.PLATFORM_REPORTED)
        ).all()

    def test_opening_balance_counts_once_and_later_increases_on_top(self, db):
        dev, fake = self.setup_rig(db)
        assert self.credits(db) == []  # it isn't a wallet credit, so it can't be taken for one

        def opening():
            return db.scalars(
                select(RevenueRecord).where(
                    RevenueRecord.source_record_id.like("clore-wallet-opening:%")
                )
            ).all()

        first = opening()
        assert len(first) == 1 and first[0].device_id == dev.id
        assert first[0].nature is RevenueNature.ACTUAL and first[0].net_amount == D("120.5")
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        assert len(opening()) == 1 and self.credits(db)[0].net_amount == D(100)

    def test_increase_is_actual_revenue_and_reaches_profit(self, db):
        dev, fake = self.setup_rig(db)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        row = self.credits(db)[0]
        assert row.nature is RevenueNature.ACTUAL and row.net_amount == D(100)
        assert row.usd_net_amount == D("1.0") and row.device_id == dev.id
        pnl = db.scalars(
            select(DailyDevicePnl).where(
                DailyDevicePnl.device_id == dev.id, DailyDevicePnl.day == NOW.date()
            )
        ).one()
        # 100 that arrived plus the 120.5 already there, at $0.01.
        assert pnl.rental_revenue_actual == D("2.205") and pnl.fees == 0

    def test_withdrawal_is_ignored(self, db):
        _dev, fake = self.setup_rig(db)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 20.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        assert self.credits(db) == []

    def test_each_partners_share_is_fixed_when_money_arrives_and_a_withdrawal_moves_none(self, db):
        from app.services import project, wallet_shares
        from app.services.sync import SYSTEM_CTX

        dev, fake = self.setup_rig(db)
        project.save_project(db, SYSTEM_CTX, None, "3090", [
            {"name": "A", "amount_usd": "3"}, {"name": "B", "amount_usd": "1"}], [dev.id], [])
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        before = wallet_shares.wallet_shares(db, {"CLORE": D("220.5")})
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 20.5}]}
        run(db, fake, NOW + timedelta(hours=2))  # the owner took 200 out
        after = wallet_shares.wallet_shares(db, {"CLORE": D("20.5")})
        shares = {p["name"]: p["coins"]["CLORE"] for p in after["partners"]}
        assert shares == {"A": D("165.375"), "B": D("55.125")}  # 3:1 of 120.5 + 100
        assert after["partners"] == before["partners"]
        assert after["received"] == {"CLORE": D("220.5")} and after["held"] == {"CLORE": D("20.5")}
        assert after["withdrawn"] == {"CLORE": D(200)} and after["unassigned"] == {}
        # In dollars, at the price when each amount arrived: $0.01 a CLORE here.
        assert sum(p["usd"] for p in after["partners"]) == D("2.2050")

    def test_an_increase_is_counted_once_over_many_passes(self, db):
        _dev, fake = self.setup_rig(db)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        for hours in (1, 2, 3):
            run(db, fake, NOW + timedelta(hours=hours))
        assert [r.net_amount for r in self.credits(db)] == [D(100)]

    def test_money_seen_before_the_device_was_linked_still_reaches_profit(self, db):
        fake = Fake()
        fake.servers = []
        run(db, fake)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        assert self.credits(db)[0].device_id is None
        fake.servers = [idle()]
        run(db, fake, NOW + timedelta(hours=2))
        dev = db.scalars(select(Device)).one()
        row = self.credits(db)[0]
        assert row.device_id == dev.id and row.net_amount == D(100)
        assert len(self.credits(db)) == 1
        pnl = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == NOW.date())).one()
        assert pnl.rental_revenue_actual == D("2.205")  # and the opening balance joins it

    def test_an_excluded_credit_stays_excluded(self, db):
        _dev, fake = self.setup_rig(db)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        row = self.credits(db)[0]
        row.superseded_by_id = row.id
        db.flush()
        run(db, fake, NOW + timedelta(hours=2))
        assert [r.superseded_by_id for r in self.credits(db)] == [row.id]

    def test_with_two_machines_a_credit_follows_their_contracts(self, db):
        fake = Fake()
        fake.servers = [{**rented(), "name": "one"}, {**idle(), "name": "two"}]
        fake.config = tenant(100.0)
        run(db, fake)
        fake.wallets = {"code": 0, "wallets": [{"name": "CLORE-Blockchain", "balance": 220.5}]}
        run(db, fake, NOW + timedelta(hours=1))
        one = db.scalars(
            select(DevicePlatformLink.device_id).where(DevicePlatformLink.external_id == "one")
        ).one()
        assert [(r.device_id, r.net_amount) for r in self.credits(db)] == [(one, D(100))]


class TestProject:
    def rig(self, api, name="Rig"):
        with api.session() as s:
            dev = device(s, name=name)
            s.commit()
            return dev.id

    def save(self, client, project_id=None, **body):
        headers = {"X-CSRF-Token": client.csrf}
        if project_id:
            return client.http.put(f"/api/projects/{project_id}", json=body, headers=headers)
        return client.http.post("/api/projects", json=body, headers=headers)

    def earn(self, api, dev_id, amount, key="x"):
        with api.session() as s:
            pid = imports.platform_id_for(s, "manual")
            day = (utcnow() - timedelta(days=1)).replace(hour=9)
            s.add(
                RevenueRecord(
                    platform_id=pid,
                    source_record_id=key,
                    device_id=dev_id,
                    stream=RevenueStream.RENTAL,
                    nature=RevenueNature.ACTUAL,
                    source=RevenueSource.MANUAL_ADJUSTMENT,
                    period_start=day,
                    period_end=day,
                    currency="USD",
                    gross_amount=D(amount),
                    net_amount=D(amount),
                    usd_net_amount=D(amount),
                )
            )
            s.commit()
        return day.date().isoformat()

    def test_two_projects_keep_their_money_and_percentages_apart(self, api):
        client = logged_in(api, Role.ADMIN)
        one, two = self.rig(api, "One"), self.rig(api, "Two")
        first = self.save(
            client,
            name="Card 1",
            device_ids=[one],
            partners=[{"name": "A", "amount_usd": "600"}, {"name": "B", "amount_usd": "400"}],
        )
        assert first.status_code == 200, first.text
        self.save(
            client,
            name="Card 2",
            device_ids=[two],
            partners=[{"name": "a", "amount_usd": "100"}, {"name": "C", "amount_usd": "300"}],
        )
        day = self.earn(api, one, 100, "one")
        self.earn(api, two, 40, "two")
        client.post("/api/accounting/recompute", json={"from": day, "to": day})
        data = client.get("/api/projects").json()
        card1, card2 = data["projects"]
        assert card1["all_time"]["net"] == "100.00000000"
        assert [p["net_usd"] for p in card1["partners"]] == ["60.00000000", "40.00000000"]
        assert card2["all_time"]["net"] == "40.00000000"
        assert [(p["name"], p["percent"]) for p in card2["partners"]] == [
            ("A", "25.000000"),  # the same person as in the first project
            ("C", "75.000000"),
        ]
        assert [p["net_usd"] for p in card2["partners"]] == ["10.00000000", "30.00000000"]
        assert data["capital_usd"] == "1400.00000000"
        assert data["all_time"]["net"] == "140.00000000"
        assert {p["name"]: p["net_usd"] for p in data["partners"]}["A"] == "70.00000000"
        assert data["unassigned"] == []
        report = client.get(
            f"/api/reports/daily?from={day}&to={day}&project_id={card2['id']}"
        ).json()
        assert report["rows"][0]["net_profit_actual"] == "40.00000000"
        assert [p["name"] for p in report["partners"]] == ["A", "C"]
        everything = client.get(f"/api/reports/daily?from={day}&to={day}").json()
        ids = {p["name"]: p["id"] for p in everything["partners"]}
        from_a = [s for s in everything["by_project"] if s["partner_id"] == ids["A"]]
        assert [(s["project"], s["percent"], s["net_usd"]) for s in from_a] == [
            ("Card 1", "60.000000", "60.00000000"),
            ("Card 2", "25.000000", "10.00000000"),
        ]

    def test_a_project_can_hold_one_card_of_a_shared_machine(self, api):
        from app.models import DeviceGpu

        client = logged_in(api, Role.ADMIN)
        rig = self.rig(api)
        with api.session() as s:
            cards = [DeviceGpu(device_id=rig), DeviceGpu(device_id=rig)]
            s.add_all(cards)
            s.commit()
            second = cards[1].id
        self.save(
            client,
            name="Rest",
            device_ids=[rig],
            partners=[{"name": "A", "amount_usd": "1"}],
        )
        self.save(
            client,
            name="Card",
            card_ids=[second],
            partners=[{"name": "B", "amount_usd": "1"}],
        )
        day = self.earn(api, rig, 100)
        client.post("/api/accounting/recompute", json={"from": day, "to": day})
        rest, card = client.get("/api/projects").json()["projects"]
        assert rest["all_time"]["net"] == "50.00000000" == card["all_time"]["net"]
        assert card["partners"][0]["net_usd"] == "50.00000000"

    def test_a_new_device_waits_for_a_choice_once_there_are_two_projects(self, api):
        client = logged_in(api, Role.ADMIN)
        partners = [{"name": "A", "amount_usd": "1"}]
        self.save(client, name="P1", partners=partners)
        self.save(client, name="P2", partners=partners)
        dev = self.rig(api)
        with api.session() as s:
            from app.services import project
            from app.services.sync import SYSTEM_CTX

            project.sync_ownership(s, SYSTEM_CTX)
            s.commit()
        data = client.get("/api/projects").json()
        assert [u["id"] for u in data["unassigned"]] == [dev]

    def test_a_project_needs_money_and_is_kept_marked_when_deleted(self, api):
        client = logged_in(api, Role.ADMIN)
        rig = self.rig(api)
        bad = self.save(
            client, name="P", device_ids=[rig], partners=[{"name": "A", "amount_usd": "0"}]
        )
        assert bad.status_code == 422
        pid = self.save(
            client, name="P", device_ids=[rig], partners=[{"name": "A", "amount_usd": "1"}]
        ).json()["projects"][0]["id"]
        headers = {"X-CSRF-Token": client.csrf}
        # Holding a machine, it is kept marked deleted (its machine archived) rather than refused.
        gone = client.http.delete(f"/api/projects/{pid}", headers=headers)
        assert gone.status_code == 200 and gone.json()["removed"] == "marked"
        assert client.get("/api/projects").json()["projects"] == []
        again = client.http.delete(f"/api/projects/{pid}", headers=headers)
        assert (again.status_code, again.json()["detail"]) == (409, "project_deleted")

    def test_partners_split_by_what_they_put_in_and_costs_come_off(self, api):
        client = logged_in(api, Role.ADMIN)
        dev_id = self.rig(api)
        r = self.save(
            client,
            name="Card",
            device_ids=[dev_id],
            partners=[
                {"name": "A", "amount_usd": "4000"},
                {"name": "B", "amount_usd": "3000"},
                {"name": "C", "amount_usd": "3000"},
            ],
        )
        assert r.status_code == 200, r.text
        data = r.json()["projects"][0]
        assert data["capital_usd"] == "10000.00000000"
        assert [p["percent"] for p in data["partners"]] == ["40.000000", "30.000000", "30.000000"]
        with api.session() as s:
            pid = imports.platform_id_for(s, "manual")
            day = (utcnow() - timedelta(days=1)).replace(hour=9)
            s.add(
                RevenueRecord(
                    platform_id=pid,
                    source_record_id="x",
                    device_id=dev_id,
                    stream=RevenueStream.RENTAL,
                    nature=RevenueNature.ACTUAL,
                    source=RevenueSource.MANUAL_ADJUSTMENT,
                    period_start=day,
                    period_end=day,
                    currency="USD",
                    gross_amount=D(100),
                    net_amount=D(100),
                    usd_net_amount=D(100),
                )
            )
            s.add(
                Expense(
                    incurred_on=day.date(),
                    category=ExpenseCategory.INTERNET,
                    description="net",
                    amount_usd=D(10),
                    allocation=ExpenseAllocation.DEVICE_ONLY,
                    device_id=dev_id,
                )
            )
            s.commit()
        assert (
            client.post(
                "/api/accounting/recompute",
                json={"from": day.date().isoformat(), "to": day.date().isoformat()},
            ).status_code
            == 200
        )
        data = client.get("/api/projects").json()["projects"][0]
        assert data["all_time"]["revenue"] == "100.00000000"
        assert data["all_time"]["expenses_by_category"]["internet"] == "10.00000000"
        assert data["all_time"]["net"] == "90.00000000"
        assert [p["net_usd"] for p in data["partners"]] == [
            "36.66666666",
            "26.66666667",
            "26.66666667",
        ]

    def test_editing_an_amount_keeps_history_and_updates_shares(self, api):
        client = logged_in(api, Role.ADMIN)
        rig = self.rig(api)
        data = self.save(
            client,
            name="P",
            device_ids=[rig],
            partners=[{"name": "A", "amount_usd": "100"}, {"name": "B", "amount_usd": "100"}],
        ).json()["projects"][0]
        ids = [p["id"] for p in data["partners"]]
        data = self.save(
            client,
            data["id"],
            name="P",
            device_ids=[rig],
            partners=[
                {"partner_id": ids[0], "name": "A", "amount_usd": "60"},
                {"partner_id": ids[1], "name": "B", "amount_usd": "140"},
            ],
        ).json()["projects"][0]
        assert [p["percent"] for p in data["partners"]] == ["30.000000", "70.000000"]
        with api.session() as s:
            assert s.scalar(select(func.count()).select_from(Contribution)) == 4

    def test_a_hand_made_split_is_left_alone(self, db):
        from app.services import ownership, project
        from app.services.sync import SYSTEM_CTX

        dev = device(db)
        a, b = (ownership.create_partner(db, SYSTEM_CTX, code=c, name=c) for c in ("A", "B"))
        asset = ownership.create_asset(
            db,
            SYSTEM_CTX,
            kind=AssetKind.DEVICE,
            name="manual",
            ownership_method=OwnershipMethod.FIXED_PERCENT,
            device_id=dev.id,
        )
        ownership.set_ownership(
            db,
            SYSTEM_CTX,
            asset_id=asset.id,
            effective_from=date(2026, 1, 1),
            method=OwnershipMethod.FIXED_PERCENT,
            shares={a.id: D(100)},
        )
        project.save_project(
            db,
            SYSTEM_CTX,
            None,
            "P",
            [
                {"partner_id": a.id, "name": "A", "amount_usd": "1"},
                {"partner_id": b.id, "name": "B", "amount_usd": "1"},
            ],
            [],
            [],
        )
        assert [s.percent for s in ownership.ownership_on(db, asset.id, date(2026, 6, 1))] == [
            D(100)
        ]


class TestTariffPerSection:
    def test_each_side_is_billed_at_its_own_price(self, api):
        from app.models.common import DeviceType, TelemetrySource
        from app.services import accounting

        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            card, miner = device(s, name="Card"), device(s, name="Miner")
            miner.device_type = DeviceType.ASIC
            today = accounting.business_today(s)
            yesterday = today - timedelta(days=1)
            start = accounting.make_day_context(s, yesterday).start + timedelta(hours=6)
            for dev in (card, miner):
                for minute in range(61):
                    s.add(
                        TelemetryReading(
                            device_id=dev.id,
                            gpu_index=0,
                            measured_at=start + timedelta(minutes=minute),
                            source=TelemetrySource.AGENT,
                            power_w=D(1000),
                        )
                    )
            s.commit()
        first = (today - timedelta(days=9)).isoformat()
        for kind, price in (("gpu", "0.04"), ("asic", "0.02")):
            body = {"kind": kind, "effective_from": first, "usd_per_kwh": price}
            # The same date on both sides is two prices, not a clash.
            assert client.post("/api/tariffs", json=body).status_code == 201
        when = yesterday.isoformat()
        client.post("/api/accounting/recompute", json={"from": when, "to": when})
        gpu = client.get("/api/electricity/summary?kind=gpu").json()
        asic = client.get("/api/electricity/summary?kind=asic").json()
        assert D(gpu["tariff_usd_per_kwh"]) == D("0.04")
        assert D(asic["tariff_usd_per_kwh"]) == D("0.02")
        assert D(gpu["yesterday"]["cost_usd"]) == D("0.04066667")
        assert D(asic["yesterday"]["cost_usd"]) == D("0.02033333")
        kinds = {t["kind"]: t["usd_per_kwh"] for t in client.get("/api/tariffs").json()}
        assert D(kinds["gpu"]) == D("0.04") and D(kinds["asic"]) == D("0.02")

    def test_a_machine_with_no_price_on_its_side_has_no_cost_from_the_other_side(self, db):
        from app.models import ElectricityTariff
        from app.services import settings as cfg_service

        db.add(ElectricityTariff(effective_from=NOW.date(), usd_per_kwh=D("0.04")))
        db.flush()
        assert cfg_service.tariff_on(db, NOW.date(), "gpu") is not None
        assert cfg_service.tariff_on(db, NOW.date(), "asic") is None


class TestElectricityUse:
    def test_use_adds_up_from_readings_by_day_month_and_machine(self, api):
        from app.models import ElectricityTariff
        from app.models.common import DeviceType, TelemetrySource
        from app.services import accounting

        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            card, miner = device(s, name="Card"), device(s, name="Miner")
            miner.device_type = DeviceType.ASIC
            today = accounting.business_today(s)
            yesterday = today - timedelta(days=1)
            start = accounting.make_day_context(s, yesterday).start + timedelta(hours=6)
            s.add(ElectricityTariff(effective_from=today - timedelta(days=9), usd_per_kwh=D("0.1")))
            for dev, watts in ((card, 377), (miner, 1000)):
                for minute in range(121):  # two hours, and the last reading holds for one minute
                    s.add(
                        TelemetryReading(
                            device_id=dev.id,
                            gpu_index=0,
                            measured_at=start + timedelta(minutes=minute),
                            source=TelemetrySource.AGENT,
                            power_w=D(watts),
                        )
                    )
            s.commit()
        when = yesterday.isoformat()
        client.post("/api/accounting/recompute", json={"from": when, "to": when})
        use = client.get("/api/electricity/summary?kind=gpu").json()
        expected = D("0.7603")  # 377 W for 121 minutes
        assert D(use["yesterday"]["kwh"]) == expected
        assert D(use["yesterday"]["kwh_estimated"]) == 0
        assert D(use["yesterday"]["cost_usd"]) == D("0.07602833")
        assert D(use["avg_kwh_per_day"]) == expected
        assert [(d["day"], D(d["kwh"])) for d in use["recent_days"]] == [(when, expected)]
        assert [(m["month"], D(m["kwh"])) for m in use["months"]] == [(when[:7], expected)]
        assert [m["name"] for m in use["machines"]] == ["Card"]
        assert D(use["machines"][0]["yesterday"]["kwh"]) == expected
        assert use["machines"][0]["first_reading_at"].startswith(when[:4])
        side = client.get("/api/electricity/summary?kind=asic").json()
        assert [m["name"] for m in side["machines"]] == ["Miner"]
        assert D(side["yesterday"]["kwh"]) == D("2.0167")  # never added to the cards' figure


class TestMonthlyAndElectricity:
    def test_monthly_bill_repeats_once_per_month_and_stops_when_voided(self, db):
        dev = device(db)
        db.add(
            Expense(
                incurred_on=date(2026, 1, 31),
                category=ExpenseCategory.INTERNET,
                description="net",
                amount_usd=D(30),
                allocation=ExpenseAllocation.DEVICE_ONLY,
                device_id=dev.id,
                reference="monthly:1",
            )
        )
        db.flush()
        assert sync.add_monthly_expenses(db, date(2026, 3, 31)) == 2
        days = sorted(db.scalars(select(Expense.incurred_on)))
        assert days == [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 28)]
        assert sync.add_monthly_expenses(db, date(2026, 3, 31)) == 0
        last = db.scalars(select(Expense).order_by(Expense.incurred_on.desc())).first()
        last.voided_at, last.void_reason = NOW, "cancelled"
        db.flush()
        assert sync.add_monthly_expenses(db, date(2026, 6, 30)) == 0

    def test_rest_of_the_machine_is_added_to_card_readings(self, db):
        from app.models import AppSetting
        from app.models import TelemetryReading as R
        from app.models.common import TelemetrySource
        from app.services import distribution
        from app.services.sync import SYSTEM_CTX

        dev = device(db)
        start = datetime(2026, 10, 10, 6, tzinfo=UTC)
        for i in range(61):
            db.add(
                R(
                    device_id=dev.id,
                    gpu_index=0,
                    measured_at=start + timedelta(minutes=i),
                    source=TelemetrySource.AGENT,
                    power_w=D(300),
                )
            )
        db.flush()
        day = date(2026, 10, 10)
        distribution.recompute_range(db, SYSTEM_CTX, day, day, NOW)
        before = (
            db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == day))
            .one()
            .energy_kwh_measured
        )
        db.add(
            AppSetting(
                key="system_overhead_watts", value=100, effective_from=start - timedelta(days=1)
            )
        )
        db.flush()
        distribution.recompute_range(db, SYSTEM_CTX, day, day, NOW)
        db.expire_all()
        after = (
            db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == day))
            .one()
            .energy_kwh_measured
        )
        assert after > before and (after - before) / before == pytest.approx(
            D(1) / D(3), rel=D("0.03")
        )

    def test_local_agent_token_is_written_once(self, db, tmp_path):
        from app.core.config import Settings

        dev = device(db)
        path = tmp_path / "agent.token"
        cfg = Settings(_env_file=None, app_env="test", local_agent_token_file=str(path))
        sync.write_local_agent_token(db, cfg)
        token = path.read_text().strip()
        assert token and dev.agent_token_hash
        first_hash = dev.agent_token_hash
        sync.write_local_agent_token(db, cfg)
        assert dev.agent_token_hash == first_hash and path.read_text().strip() == token


class TestLocalAgentToken:
    def settings(self, path):
        from app.core.config import Settings

        return Settings(_env_file=None, app_env="test", local_agent_token_file=str(path))

    def test_renewing_on_the_page_doesnt_stop_the_readings_for_good(self, db, tmp_path):
        dev = device(db)
        path = tmp_path / "agent.token"
        sync.write_local_agent_token(db, self.settings(path))
        old = path.read_text().strip()
        dev.agent_token_hash = "someone-renewed-it-on-the-page"  # noqa: S105
        sync.write_local_agent_token(db, self.settings(path))
        import hashlib

        new = path.read_text().strip()
        assert new != old and dev.agent_token_hash == hashlib.sha256(new.encode()).hexdigest()

    def test_a_lost_file_is_made_again(self, db, tmp_path):
        dev = device(db)
        path = tmp_path / "agent.token"
        sync.write_local_agent_token(db, self.settings(path))
        path.unlink()
        sync.write_local_agent_token(db, self.settings(path))
        assert path.exists() and dev.agent_token_hash

    def test_with_a_second_machine_the_token_stays_with_the_rental_rig(self, db, tmp_path):
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        rig = db.scalars(select(Device)).one()
        other = device(db, name="Rig 3060")
        sync.write_local_agent_token(db, self.settings(tmp_path / "agent.token"))
        assert rig.agent_token_hash and other.agent_token_hash is None


class TestElectricityGaps:
    def test_working_time_without_a_reading_uses_what_the_machine_really_draws(self, db):
        from app.models import TelemetryReading as R
        from app.models.common import TelemetrySource
        from app.services import accounting

        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake, NOW - timedelta(hours=4))
        run(db, fake, NOW)
        rig = db.scalars(select(Device)).one()
        for minutes in range(3):
            db.add(
                R(
                    device_id=rig.id,
                    gpu_index=0,
                    measured_at=NOW - timedelta(minutes=minutes) + timedelta(minutes=2),
                    source=TelemetrySource.AGENT,
                    power_w=D(400),
                )
            )
        db.flush()
        pnl = accounting.compute_day(db, NOW.date(), NOW + timedelta(minutes=3))[0]
        assert pnl.energy_kwh_estimated == D("1.6000")  # 4 rented hours at 400 W
        assert "no_rated_power_rental" not in pnl.inputs["flags"]


class TestTariffDelete:
    def test_deleting_a_mistake_recalculates_the_books(self, api):
        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        day = utcnow().date()
        first, second = str(day - timedelta(days=2)), str(day - timedelta(days=1))
        good = client.post(
            "/api/tariffs", json={"effective_from": first, "usd_per_kwh": "0.04"}
        ).json()
        bad = client.post(
            "/api/tariffs", json={"effective_from": second, "usd_per_kwh": "9"}
        ).json()
        headers = {"X-CSRF-Token": client.csrf}
        assert client.http.delete(f"/api/tariffs/{bad['id']}", headers=headers).status_code == 204
        assert [x["id"] for x in client.get("/api/tariffs").json()] == [good["id"]]
        assert client.http.delete(f"/api/tariffs/{bad['id']}", headers=headers).status_code == 404
        assert dev_id

    def test_a_viewer_cant_delete(self, api):
        viewer = logged_in(api, Role.VIEWER)
        headers = {"X-CSRF-Token": viewer.csrf}
        assert viewer.http.delete("/api/tariffs/1", headers=headers).status_code == 403


class TestFailures:
    def test_outage_then_recovery(self, db):
        """§18.9: an outage adds nothing and isn't called success; the next pass catches up."""
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake)
        fake.down = True
        run(db, fake, NOW + timedelta(hours=1))
        account = clore_account(db)
        assert account.status is IntegrationStatus.ERROR and account.last_error
        assert (
            db.scalars(select(SyncRun).order_by(SyncRun.id.desc())).first().status
            is SyncStatus.FAILED
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(Alert)
                .where(Alert.kind == AlertKind.SYNC_FAILED, Alert.resolved_at.is_(None))
            )
            == 1
        )
        assert db.scalar(select(func.count()).select_from(DeviceStatusSnapshot)) == 1

        fake.down = False
        run(db, fake, NOW + timedelta(hours=2))
        assert account.status is IntegrationStatus.OK and account.last_error is None
        assert (
            db.scalar(select(func.count()).select_from(Alert).where(Alert.resolved_at.is_(None)))
            == 0
        )
        assert db.scalars(select(Rental)).one().status is RentalStatus.ACTIVE

    def test_one_platform_failing_doesnt_stop_the_other(self, db):
        fake = Fake()
        fake.clore_code = 3
        run(db, fake, cfg=kryptex_cfg())
        assert clore_account(db).status is IntegrationStatus.ERROR
        assert kryptex_account(db).status is IntegrationStatus.OK

    def test_refusal_backs_off_instead_of_hammering(self, db):
        fake = Fake()
        fake.kryptex_block = httpx.Response(
            403, text="<html>CrowdSec</html>", headers={"content-type": "text/html"}
        )
        run(db, fake, cfg=kryptex_cfg())
        account = kryptex_account(db)
        assert account.status is IntegrationStatus.ERROR and account.config["backoff_until"]
        count = len([c for c in fake.calls if c[0] == "pool.kryptex.com"])
        assert count == 1  # stops at the first refusal
        run(db, fake, NOW + timedelta(hours=1), cfg=kryptex_cfg())
        assert len([c for c in fake.calls if c[0] == "pool.kryptex.com"]) == count
        fake.kryptex_block = None
        run(db, fake, NOW + timedelta(hours=7), cfg=kryptex_cfg())
        assert kryptex_account(db).status is IntegrationStatus.OK
        assert "backoff_until" not in kryptex_account(db).config

    def test_no_accounts_means_no_success_claim(self, db):
        from app.core.config import Settings

        run(db, Fake(), cfg=Settings(_env_file=None, app_env="test"))
        assert db.scalar(select(func.count()).select_from(SyncRun)) == 0


CGMINER_SUMMARY = {
    "SUMMARY": {
        "Elapsed": 504929,
        "GHS 5s": 89756.22,
        "Accepted": 27323,
        "Rejected": 16,
        "Stale": 45,
    }
}
CGMINER_STATS = {
    "STATS": [
        {"Type": "Antminer X1 (GMiner 1.30)"},
        {
            "fan_num": 4,
            "fan1": 5953,
            "fan2": 6010,
            "chain_rate1": "30019.60",
            "chain_consumption1": 587,
            "temp_chip1": "59-69",
            "chain_rate2": "29851.76",
            "chain_consumption2": 587,
            "temp_chip2": "61-70",
        },
    ]
}
CGMINER_POOLS = {
    "POOLS": [
        {"URL": "stratum+tcp://192.168.1.154:3351", "Stratum Active": True},
        {"URL": "bch-ae.kryptex.network:7015", "Stratum Active": False},
    ]
}
ICERIVER_REPLY = {
    "error": 0,
    "data": {
        "rtpow": "368.58M",
        "runtime": "22:09:00:24",
        "fans": [3978, 3710, 0, 0],
        "boards": [{"rtpow": "368.58M", "intmp": 60.0, "outtmp": 69.0}],
        "pools": [
            {
                "addr": "stratum+tcp://aleo.hk.zk.work:20005",
                "connect": 1.0,
                "accepted": 588977.0,
                "rejected": 282.0,
            }
        ],
    },
}


class TestMachines:
    def test_an_empty_board_slot_isnt_shown_as_a_board(self):
        from app.integrations import machines as api

        detail = CGMINER_STATS["STATS"][1]
        stats = {
            "STATS": [
                CGMINER_STATS["STATS"][0],
                {**detail, "chain_rate3": "0", "temp_chip3": "0-0-0-0", "chain_consumption3": 0},
            ]
        }
        r = api.parse_cgminer(CGMINER_SUMMARY, stats, CGMINER_POOLS)
        assert [b.name for b in r.boards] == ["Hashboard 1", "Hashboard 2"]

    def test_a_cgminer_reply_reads_as_what_its_own_page_shows(self):
        from app.integrations import machines as api

        r = api.parse_cgminer(CGMINER_SUMMARY, CGMINER_STATS, CGMINER_POOLS)
        assert r.hashrate_hs == D("89756220000000.00")
        assert [b.temp_c for b in r.boards] == [D(69), D(70)]
        assert sum(b.power_w for b in r.boards) == 1174
        assert r.fans_rpm == [5953, 6010] and r.accepted == 27323
        assert r.pool == "stratum+tcp://192.168.1.154:3351"

    def test_an_iceriver_reply_reads_as_what_its_own_page_shows(self):
        from app.integrations import machines as api

        r = api.parse_iceriver(ICERIVER_REPLY)
        assert r.hashrate_hs == D("368580000.00")
        assert r.boards[0].temp_c == D("69.0") and r.boards[0].power_w is None
        assert r.fans_rpm == [3978, 3710]
        assert r.uptime_seconds == 22 * 86400 + 9 * 3600 + 24

    def test_only_status_questions_are_ever_sent_to_a_machine(self):
        from app.integrations import machines as api

        assert set(api.CGMINER_QUESTIONS) == {"summary", "stats", "pools"}

    def run(self, db, monkeypatch, balance, at, fail=False, watts="", daily=""):
        from app.integrations import machines as api
        from app.integrations.base import IntegrationError
        from app.services import machines

        def cgminer(_ip, *_args):
            if fail:
                raise IntegrationError("network", "192.168.1.14: timeout")
            return api.parse_cgminer(CGMINER_SUMMARY, CGMINER_STATS, CGMINER_POOLS)

        def handle(request):
            if "explorer" in request.url.host:
                return httpx.Response(200, json=f"{balance}u64")
            return httpx.Response(200, json=ICERIVER_REPLY)

        monkeypatch.setattr(api, "read_cgminer", cgminer)
        rows = [
            {
                "name": "Miner A",
                "kind": "cgminer",
                "ip": "192.168.1.14",
                "address": "",
                "coin": "",
                "usd_per_day": daily,
            },
            {
                "name": "Miner B",
                "kind": "iceriver",
                "ip": "192.168.1.6",
                "address": "aleo1x",
                "coin": "ALEO",
                "watts": watts,
            },
        ]
        return machines.read_all(db, rows, at, httpx.MockTransport(handle))

    def test_a_machine_without_a_power_reading_counts_the_entered_watts_as_estimated(
        self, db, monkeypatch
    ):
        from app.services import accounting, machines

        self.run(db, monkeypatch, 370105845, NOW - timedelta(hours=1), watts="482")
        self.run(db, monkeypatch, 370105845, NOW, watts="482")
        rows = {m["name"]: m for m in machines.summary(db)}
        assert rows["Miner B"]["power_w"] is None and rows["Miner B"]["rated_power_w"] == 482
        assert rows["Miner A"]["rated_power_w"] is None
        miner_b = db.scalars(select(Device).where(Device.name == "Miner B")).one()
        row = next(r for r in accounting.compute_day(db, NOW.date(), NOW)
                   if r.device_id == miner_b.id)
        assert row.energy_kwh_measured == 0
        assert row.energy_kwh_estimated == D("0.4820")

    def test_the_owners_daily_figure_shows_but_never_counts_as_income(self, db, monkeypatch):
        from app.services import accounting, machines

        self.run(db, monkeypatch, 370105845, NOW - timedelta(hours=1), daily="2.9")
        self.run(db, monkeypatch, 370105845, NOW, daily="2.9")
        rows = {m["name"]: m for m in machines.summary(db)}
        assert rows["Miner A"]["estimate_usd_per_day"] == D("2.90")
        assert rows["Miner B"]["estimate_usd_per_day"] is None
        miner_a = db.scalars(select(Device).where(Device.name == "Miner A")).one()
        row = next(r for r in accounting.compute_day(db, NOW.date(), NOW)
                   if r.device_id == miner_a.id)
        assert row.mining_revenue_actual == 0
        assert rows["Miner A"]["month_usd"] == 0

    def test_the_lists_watts_are_kept_as_imported_and_never_replace_the_owners_figure(
        self, db, monkeypatch
    ):
        from app.services import settings as cfg_service

        self.run(db, monkeypatch, 370105845, NOW - timedelta(hours=1), watts="482")
        miner_b = db.scalars(select(Device).where(Device.name == "Miner B")).one()
        rate = cfg_service.device_rate_on(db, miner_b.id, NOW.date())
        assert rate.power_w_mining == 482
        rate.power_w_mining = 500
        self.run(db, monkeypatch, 370105845, NOW, watts="482")
        assert rate.power_w_mining == 500

    def test_machines_appear_with_real_readings_and_a_wallet_counts_only_increases(
        self, db, monkeypatch
    ):
        from app.services import devices as device_service
        from app.services import machines

        db.add(
            FxRate(
                base="ALEO", quote="USD", rate=D("0.03"), as_of=NOW - timedelta(days=1), source="t"
            )
        )
        db.flush()
        self.run(db, monkeypatch, 370105845, NOW)
        rows = {m["name"]: m for m in machines.summary(db)}
        assert rows["Miner A"]["power_w"] == D(1174) and rows["Miner A"]["ok"] is True
        assert rows["Miner B"]["balance"] == "370.105845" and rows["Miner B"]["power_w"] is None
        miner_a = db.scalars(select(Device).where(Device.name == "Miner A")).one()
        assert device_service.current_snapshot(db, miner_a.id).state is OperatingState.RUNNING
        credits = select(RevenueRecord).where(RevenueRecord.source == RevenueSource.WALLET_PAYOUT)
        assert db.scalars(credits).all() == []  # the starting balance isn't income
        self.run(db, monkeypatch, 372105845, NOW + timedelta(minutes=5))
        assert db.scalars(credits).all() == []  # not read again within its interval
        self.run(db, monkeypatch, 372105845, NOW + timedelta(minutes=15))
        row = db.scalars(credits).one()
        assert row.net_amount == D(2) and row.usd_net_amount == D("0.06")
        assert row.nature is RevenueNature.ACTUAL
        self.run(db, monkeypatch, 100000000, NOW + timedelta(minutes=30))  # a withdrawal
        assert len(db.scalars(credits).all()) == 1

    def test_a_machine_that_doesnt_answer_says_so_and_the_other_still_reads(self, db, monkeypatch):
        from app.services import machines

        outcome = self.run(db, monkeypatch, 1000000, NOW, fail=True)
        assert outcome["Miner B"] == "ok" and "timeout" in outcome["Miner A"]
        rows = {m["name"]: m for m in machines.summary(db)}
        assert rows["Miner A"]["ok"] is False and "timeout" in rows["Miner A"]["error"]

    def test_the_regular_sync_leaves_these_accounts_alone(self, db, monkeypatch):
        self.run(db, monkeypatch, 1000000, NOW)
        run(db, Fake(), NOW + timedelta(hours=1))


class TestSections:
    def devices(self, api):
        from app.models.common import DeviceType

        with api.session() as s:
            card, asic = device(s, name="Card"), device(s, name="Miner")
            asic.device_type = DeviceType.ASIC
            s.commit()
            return card.id, asic.id

    def test_cards_and_asic_machines_never_add_together(self, api):
        client = logged_in(api, Role.ADMIN)
        card, asic = self.devices(api)
        headers = {"X-CSRF-Token": client.csrf}

        def save(**body):
            return client.http.post("/api/projects", json=body, headers=headers)

        partners = [{"name": "A", "amount_usd": "100"}]
        assert save(name="Cards", device_ids=[card], partners=partners).status_code == 200
        # An ASIC machine can't go into a graphics-card project.
        refused = save(name="Mixed", device_ids=[asic], partners=partners, kind="gpu")
        assert refused.status_code == 422
        assert (
            save(name="ASIC", device_ids=[asic], partners=partners, kind="asic").status_code == 200
        )
        with api.session() as s:
            for dev, key in ((card, "c"), (asic, "a")):
                pid = imports.platform_id_for(s, "manual")
                day = (utcnow() - timedelta(days=1)).replace(hour=9)
                s.add(
                    RevenueRecord(
                        platform_id=pid,
                        source_record_id=key,
                        device_id=dev,
                        stream=RevenueStream.RENTAL,
                        nature=RevenueNature.ACTUAL,
                        source=RevenueSource.MANUAL_ADJUSTMENT,
                        period_start=day,
                        period_end=day,
                        currency="USD",
                        gross_amount=D(30 if dev == card else 70),
                        net_amount=D(30 if dev == card else 70),
                        usd_net_amount=D(30 if dev == card else 70),
                    )
                )
            s.commit()
        when = day.date().isoformat()
        client.post("/api/accounting/recompute", json={"from": when, "to": when})
        gpu = client.get("/api/projects?kind=gpu").json()
        side = client.get("/api/projects?kind=asic").json()
        assert [p["name"] for p in gpu["projects"]] == ["Cards"]
        assert [p["name"] for p in side["projects"]] == ["ASIC"]
        assert gpu["all_time"]["net"] == "30.00000000" and side["all_time"]["net"] == "70.00000000"
        assert {a["name"] for a in gpu["assignable"]} == {"Card"}
        assert {a["name"] for a in side["assignable"]} == {"Miner"}
        assert side["wallet_project_id"] is None
        partner = gpu["partners"][0]  # the same person in both, owed each side's money on that side
        assert partner["net_usd"] == "30.00000000" and partner["balance_usd"] == "30.00000000"
        assert side["partners"][0]["balance_usd"] == "70.00000000"
        pay = {"partner_id": partner["id"], "kind": "withdrawal", "occurred_on": when}
        asic_project = side["projects"][0]["id"]
        client.post(
            "/api/partner-transactions",
            json={**pay, "amount_usd": "20", "project_id": asic_project},
        )
        assert D(client.get("/api/projects?kind=gpu").json()["partners"][0]["balance_usd"]) == 30
        assert D(client.get("/api/projects?kind=asic").json()["partners"][0]["balance_usd"]) == 50
        # With no project named it pays off the first project, then the excess stays on the last.
        client.post("/api/partner-transactions", json={**pay, "amount_usd": "40"})
        gpu, side = (client.get(f"/api/projects?kind={k}").json() for k in ("gpu", "asic"))
        assert D(gpu["projects"][0]["partners"][0]["paid_out_usd"]) == 30
        assert D(gpu["partners"][0]["balance_usd"]) == 0
        assert D(side["partners"][0]["paid_out_usd"]) == 30
        assert D(side["partners"][0]["balance_usd"]) == 40
        balances = client.get("/api/partners/balances?kind=asic").json()
        assert D(balances[0]["balance_usd"]) == 40 and D(balances[0]["net_realized_usd"]) == 70
        whole = client.get("/api/partners/balances").json()
        assert D(whole[0]["balance_usd"]) == 40 and D(whole[0]["paid_out_usd"]) == 60
        listed = client.get("/api/assets?kind=asic").json()
        assert {"Miner"} <= {a["name"] for a in listed} and "Card" not in {
            a["name"] for a in listed
        }
        payments = client.get("/api/partner-transactions?kind=gpu").json()
        assert [x["project_id"] for x in payments] == [None]
        url = f"/api/reports/daily?from={when}&to={when}"
        assert client.get(url + "&kind=gpu").json()["rows"][0]["net_profit_actual"] == "30.00000000"
        assert (
            client.get(url + "&kind=asic").json()["rows"][0]["net_profit_actual"] == "70.00000000"
        )
        day_view = client.get(f"/api/reports/day/{when}?kind=asic").json()
        assert [d["device_name"] for d in day_view["devices"]] == ["Miner"]

    def test_an_asic_machine_joins_a_project_only_when_the_owner_ticks_it(self, api):
        from app.models.common import DeviceType
        from app.services import project
        from app.services.audit import AuditContext

        client = logged_in(api, Role.ADMIN)
        _card, asic = self.devices(api)
        with api.session() as s:
            other = device(s, name="Other miner")
            other.device_type = DeviceType.ASIC
            s.commit()
            other_id = other.id
        response = client.http.post(
            "/api/projects",
            headers={"X-CSRF-Token": client.csrf},
            json={
                "name": "One",
                "kind": "asic",
                "device_ids": [asic],
                "partners": [{"name": "A", "amount_usd": "1"}],
            },
        )
        assert response.status_code == 200
        with api.session() as s:
            project.sync_ownership(s, AuditContext(None, None, "test"))
            s.commit()
        side = client.get("/api/projects?kind=asic").json()
        assert side["projects"][0]["device_ids"] == [asic]
        assert other_id in [a["id"] for a in side["assignable"]]

    def test_a_shared_bill_stays_on_its_own_side(self, db):
        from app.services import accounting

        card = device(db, name="Card")
        from app.models.common import DeviceType

        asic = device(db, name="Miner")
        asic.device_type = DeviceType.ASIC
        db.add(
            Expense(
                incurred_on=NOW.date(),
                category=ExpenseCategory.INTERNET,
                description="net",
                amount_usd=D(10),
                allocation=ExpenseAllocation.EQUAL_PER_DEVICE,
                allocation_detail={"kind": "asic"},
            )
        )
        db.flush()
        rows = {r.device_id: r for r in accounting.compute_day(db, NOW.date(), NOW)}
        assert rows[asic.id].other_expenses == D(10) and rows[card.id].other_expenses == 0

    def test_an_asics_power_is_not_topped_up_with_the_rest_of_the_machine(self, db):
        from app.models import AppSetting
        from app.models.common import DeviceType, TelemetrySource
        from app.services import accounting

        asic = device(db, name="Miner")
        asic.device_type = DeviceType.ASIC
        db.add(
            AppSetting(
                key="system_overhead_watts", value=500, effective_from=NOW - timedelta(days=1)
            )
        )
        start = NOW - timedelta(hours=1)
        for minute in range(61):
            db.add(
                TelemetryReading(
                    device_id=asic.id,
                    gpu_index=0,
                    measured_at=start + timedelta(minutes=minute),
                    source=TelemetrySource.AGENT,
                    power_w=D(1000),
                )
            )
        db.flush()
        row = accounting.compute_day(db, NOW.date(), NOW)[0]
        assert row.energy_kwh_measured == D("1.0000")

    def test_income_entered_by_hand_reaches_profit_and_can_be_removed(self, api):
        client = logged_in(api, Role.ADMIN)
        _card, asic = self.devices(api)
        client.http.post(
            "/api/projects",
            headers={"X-CSRF-Token": client.csrf},
            json={
                "name": "ASIC",
                "kind": "asic",
                "device_ids": [asic],
                "partners": [{"name": "A", "amount_usd": "1"}],
            },
        )
        day = (utcnow() - timedelta(days=1)).date().isoformat()
        body = {
            "device_id": asic,
            "day": day,
            "amount": "12.5",
            "currency": "USD",
            "note": "from Kryptex",
        }
        created = client.post("/api/mining/manual", json=body)
        assert created.status_code == 201, created.text
        side = client.get("/api/projects?kind=asic").json()
        assert (
            side["all_time"]["mining"] == "12.50000000" and side["all_time"]["net"] == "12.50000000"
        )
        assert side["partners"][0]["net_usd"] == "12.50000000"
        assert client.get("/api/mining/manual").json()["rows"][0]["note"] == "from Kryptex"
        future = (utcnow() + timedelta(days=3)).date().isoformat()
        assert client.post("/api/mining/manual", json={**body, "day": future}).status_code == 422
        rid = created.json()["id"]
        headers = {"X-CSRF-Token": client.csrf}
        assert client.http.delete(f"/api/mining/manual/{rid}", headers=headers).status_code == 204
        assert D(client.get("/api/projects?kind=asic").json()["all_time"]["net"]) == 0


class TestOpeningBalanceInComparison:
    def test_comparison_leaves_the_opening_balance_out_of_the_rental_rate(self, db):
        from app.services import comparison

        dev = device(db)
        rate(db, dev)
        fake = Fake()
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake)
        run(db, fake, NOW + timedelta(hours=1))
        result = comparison.compare_device(db, dev, NOW.date(), NOW.date())
        assert result["rental"]["source"] != "actual"


class TestPartnersPage:
    def setup(self, api):
        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            rig, small = device(s, name="Big"), device(s, name="Small")
            ids = rig.id, small.id
            s.commit()
        three = [
            {"name": "A", "amount_usd": "200"},
            {"name": "B", "amount_usd": "100"},
            {"name": "C", "amount_usd": "100"},
        ]
        two = [{"name": "A", "amount_usd": "50"}, {"name": "C", "amount_usd": "50"}]
        client.post(
            "/api/projects", json={"name": "Main", "device_ids": [ids[0]], "partners": three}
        )
        client.post(
            "/api/projects", json={"name": "Other", "device_ids": [ids[1]], "partners": two}
        )
        with api.session() as s:
            from app.models.common import TelemetrySource
            from app.services import accounting

            platform = imports.platform_id_for(s, "manual")
            today = accounting.business_today(s)
            yesterday = today - timedelta(days=1)
            start = accounting.make_day_context(s, yesterday).start + timedelta(hours=6)
            for dev, usd in ((ids[0], "100"), (ids[1], "0")):
                if D(usd):
                    s.add(
                        RevenueRecord(
                            platform_id=platform,
                            source_record_id=f"x{dev}",
                            device_id=dev,
                            stream=RevenueStream.RENTAL,
                            nature=RevenueNature.ACTUAL,
                            source=RevenueSource.MANUAL_ADJUSTMENT,
                            period_start=start,
                            period_end=start,
                            currency="USD",
                            gross_amount=D(usd),
                            net_amount=D(usd),
                            usd_net_amount=D(usd),
                        )
                    )
                for minute in range(60):
                    s.add(
                        TelemetryReading(
                            device_id=dev,
                            gpu_index=0,
                            measured_at=start + timedelta(minutes=minute),
                            source=TelemetrySource.AGENT,
                            power_w=D(3000),
                        )
                    )
            s.commit()
        first = (today - timedelta(days=9)).isoformat()
        client.post(
            "/api/tariffs", json={"kind": "gpu", "effective_from": first, "usd_per_kwh": "1"}
        )
        when = yesterday.isoformat()
        client.post("/api/accounting/recompute", json={"from": when, "to": when})
        return client, when

    def statement(self, client, query="preset=all"):
        return client.get(f"/api/partners/statement?kind=gpu&{query}").json()

    def by_name(self, data):
        return {p["name"]: p for p in data["partners"]}

    def test_income_goes_by_ownership_and_electricity_equally(self, api):
        client, _ = self.setup(api)
        data = self.statement(client)
        rows = self.by_name(data)
        # Main: $100 at 50/25/25, $3 of electricity at $1 each. Other: $3 between two, no income.
        assert D(rows["A"]["revenue"]) == 50 and D(rows["B"]["revenue"]) == 25
        assert D(rows["A"]["electricity"]) == D("2.5") and D(rows["B"]["electricity"]) == 1
        assert D(rows["A"]["net"]) == D("47.5")
        assert D(rows["B"]["net"]) == 24 and D(rows["C"]["net"]) == D("22.5")
        assert D(data["totals"]["net"]) == 94 and D(rows["A"]["owed"]) == D("47.5")

    def test_paid_zeroes_the_counter_stays_on_record_and_can_be_undone(self, api):
        client, when = self.setup(api)
        partner = self.by_name(self.statement(client))["A"]["id"]
        body = {"kind": "gpu", "occurred_on": when}
        rows = client.post(f"/api/partners/{partner}/settle", json=body).json()
        assert (
            len(rows) == 2 and len({r["reference"] for r in rows}) == 1
        )  # both projects, one press
        after = self.by_name(self.statement(client))["A"]
        assert (
            D(after["owed"]) == 0 and D(after["paid"]) == D("47.5") and D(after["net"]) == D("47.5")
        )
        project = client.get("/api/projects?kind=gpu").json()["partners"][0]
        assert D(project["balance_usd"]) == 0
        again = client.post(f"/api/partners/{partner}/settle", json=body)
        assert again.status_code == 422
        assert client.post(f"/api/partner-transactions/{rows[0]['id']}/undo").status_code == 200
        assert D(self.by_name(self.statement(client))["A"]["owed"]) == D("47.5")
        kept = client.get("/api/partner-transactions?kind=gpu").json()
        assert len(kept) == 2 and all(x["voided_at"] for x in kept)

    def test_part_of_what_is_owed_and_not_more(self, api):
        client, when = self.setup(api)
        partner = self.by_name(self.statement(client))["A"]["id"]
        body = {"kind": "gpu", "occurred_on": when}
        over = client.post(f"/api/partners/{partner}/settle", json={**body, "amount_usd": "999"})
        assert over.status_code == 422
        client.post(f"/api/partners/{partner}/settle", json={**body, "amount_usd": "10"})
        assert D(self.by_name(self.statement(client))["A"]["owed"]) == D("37.5")

    def test_the_period_changes_what_was_earned_but_not_what_is_owed(self, api):
        client, when = self.setup(api)
        data = self.statement(client, "from=2020-01-01&to=2020-01-31")
        assert D(self.by_name(data)["A"]["net"]) == 0 and D(self.by_name(data)["A"]["owed"]) == D(
            "47.5"
        )
        assert (
            D(data["electricity"][0]["cost_usd"]) == 0 and D(data["electricity"][0]["due_usd"]) == 3
        )
        client.post(
            f"/api/partners/{self.by_name(data)['A']['id']}/settle",
            json={"kind": "gpu", "occurred_on": when},
        )
        outside = self.statement(client, "from=2020-01-01&to=2020-01-31")
        assert D(self.by_name(outside)["A"]["paid"]) == 0

    def test_a_partner_opens_into_their_projects(self, api):
        client, _ = self.setup(api)
        a = self.by_name(self.statement(client))["A"]
        rows = {x["name"]: x for x in a["projects"]}
        assert set(rows) == {"Main", "Other"}
        assert D(rows["Main"]["percent"]) == 50 and D(rows["Main"]["contributed"]) == 200
        assert D(rows["Main"]["total_net"]) == 49 and D(rows["Other"]["total_net"]) == D("-1.5")
        assert D(rows["Main"]["owed"]) + D(rows["Other"]["owed"]) == D(a["owed"])
        outside = self.statement(client, "from=2020-01-01&to=2020-01-31")
        row = self.by_name(outside)["A"]["projects"][0]
        assert D(row["net"]) == 0 and D(row["total_net"]) == 49

    def test_the_electricity_bill_is_paid_kept_and_undone(self, api):
        client, when = self.setup(api)
        data = self.statement(client)
        main = data["electricity"][0]
        assert D(main["kwh"]) == 3 and D(main["cost_usd"]) == 3 and D(main["per_partner_usd"]) == 1
        # What each partner is charged, as their invoice says, plus what nobody pays, is the cost.
        charged = sum((D(c["usd"]) for c in main["charged"]), D(0))
        assert len(main["charged"]) == 3
        assert charged + D(main["uncharged_usd"]) == D(main["cost_usd"])
        net = data["totals"]["net"]
        body = {"project_id": main["project_id"], "paid_on": when}
        assert client.post("/api/electricity-payments", json=body).status_code == 201
        data = self.statement(client)
        assert (
            D(data["electricity"][0]["due_usd"]) == 0 and D(data["electricity"][0]["paid_usd"]) == 3
        )
        assert data["totals"]["net"] == net  # the cost was already off profit
        assert client.post("/api/electricity-payments", json=body).status_code == 422
        payment = data["electricity_payments"][0]["id"]
        assert client.post(f"/api/electricity-payments/{payment}/undo").status_code == 200
        data = self.statement(client)
        assert D(data["electricity"][0]["due_usd"]) == 3
        assert data["electricity_payments"][0]["voided_at"]


class TestWorkerRunningTime:
    def snaps(self, db, *readings):
        from app.models.common import OperatingState as S

        account = IntegrationAccount(
            platform_id=imports.platform_id_for(db, "kryptex"),
            label="PRL x",
            config={"coin": "prl", "address": "prl1x"},
        )
        db.add(account)
        db.flush()
        now = utcnow()
        rows = [
            DeviceStatusSnapshot(
                integration_account_id=account.id,
                external_id="pc",
                captured_at=now - timedelta(minutes=minutes),
                state=S.RUNNING if running else S.STOPPED,
            )
            for minutes, running in readings
        ]
        db.add_all(rows)
        db.flush()
        return rows[0]

    def run_time(self, db, *readings):
        from app.api.integrations import _running_seconds

        return _running_seconds(db, self.snaps(db, *readings))

    def test_it_counts_back_to_when_the_run_began(self, db):
        seconds = self.run_time(db, (1, True), (61, True), (121, True), (181, False))
        assert 121 * 60 <= seconds < 122 * 60

    def test_a_long_silence_breaks_the_run(self, db):
        seconds = self.run_time(db, (1, True), (61, True), (400, True))
        assert 61 * 60 <= seconds < 62 * 60

    def test_a_stopped_worker_has_none(self, db):
        assert self.run_time(db, (1, False), (61, True)) is None


class TestMiningEarnings:
    """Per-day earnings from the books, checked against the pool's chart and the network."""

    def setup(self, db, coin="bch"):
        from app.models.common import DeviceType

        platform = imports.platform_id_for(db, "kryptex")
        account = IntegrationAccount(
            platform_id=platform, label=f"{coin} x", config={"coin": coin, "address": "x1"}
        )
        db.add(account)
        rig = device(db, name="Miner A")
        rig.device_type = DeviceType.ASIC
        link(db, rig, account, "worker1", PlatformRole.MINING)
        db.add(FxRate(base=coin.upper(), quote="USD", rate=D(280), as_of=utcnow(), source="t"))
        db.flush()
        return rig, account

    def day(self, db, rig, back, mining, down="0", actual="0", unconfirmed="0"):
        from app.models import DailyDevicePnl
        from app.models.common import MiningRecognition
        from app.services import accounting

        db.add(
            DailyDevicePnl(
                device_id=rig.id,
                day=accounting.business_today(db) - timedelta(days=back),
                mining_hours=D(mining),
                downtime_hours=D(down),
                mining_recognition=MiningRecognition.PLATFORM_REPORTED,
                mining_revenue_actual=D(actual),
                mining_revenue_unconfirmed=D(unconfirmed),
            )
        )
        db.flush()

    def raw(self, db, account, endpoint, payload, at=None):
        from app.models import PlatformSnapshot, SyncRun
        from app.models.common import SyncStatus

        run_row = SyncRun(
            integration_account_id=account.id,
            job="test",
            started_at=utcnow(),
            status=SyncStatus.SUCCESS,
        )
        db.add(run_row)
        db.flush()
        db.add(
            PlatformSnapshot(
                sync_run_id=run_row.id,
                integration_account_id=account.id,
                endpoint=endpoint,
                captured_at=at or utcnow(),
                http_status=200,
                payload=payload,
            )
        )
        db.flush()

    def speed(self, db, rig, account, hs, hours=24, step=30):
        now = utcnow()
        for minutes in range(hours * 60, -1, -step):
            db.add(
                DeviceStatusSnapshot(
                    integration_account_id=account.id,
                    external_id="worker1",
                    device_id=rig.id,
                    captured_at=now - timedelta(minutes=minutes),
                    state=OperatingState.RUNNING,
                    online=True,
                    hashrate=D(hs),
                    hashrate_unit="H/s",
                )
            )
        db.flush()

    def test_measured_averages_whole_days_and_leaves_partial_ones_out(self, db):
        from app.services import earnings

        rig, _account = self.setup(db)
        self.day(db, rig, 3, mining="10", actual="1")  # mining began part way through
        self.day(db, rig, 2, mining="24", actual="2.5")
        self.day(db, rig, 1, mining="23", down="1", actual="2", unconfirmed="1")
        self.day(db, rig, 0, mining="5", actual="1")  # today, still running
        row = earnings.device_earnings(db, rig, utcnow())
        assert row["measured"] == {"usd": D("2.75"), "days": 2}
        assert row["per_day"] == D("2.75") and row["basis"] == "measured"
        assert row["today"] == D("1") and row["side"] == "asic"
        # this month's mining and its unconfirmed part: the machines table's own figures
        from app.services import accounting, machines

        assert (row["month_usd"], row["month_unconfirmed_usd"]) == (
            machines._month_income(db, rig.id), machines._month_unconfirmed(db, rig.id))  # noqa: SLF001
        if accounting.business_today(db).day > 1:
            assert row["month_unconfirmed_usd"] == 1

    def test_the_pools_chart_leaves_out_the_first_part_day_and_the_running_day(self, db):
        from app.services import earnings

        rig, account = self.setup(db)
        today = utcnow().date()

        def ms(back):
            moment = datetime(today.year, today.month, today.day, tzinfo=UTC)
            return int((moment - timedelta(days=back)).timestamp() * 1000)

        chart = [
            {"timestamp": ms(3), "reward": 0},
            {"timestamp": ms(2), "reward": 0.0027},
            {"timestamp": ms(1), "reward": 0.0097},
            {"timestamp": ms(0), "reward": 0.006},
        ]
        self.raw(db, account, "reward-chart", chart)
        pool = earnings.device_earnings(db, rig, utcnow())["pool"]
        assert pool["days"] == 1 and pool["usd"] == D("2.72")  # 0.0097 BCH at $280

    def test_expected_comes_from_the_machines_own_hashrate_and_the_network(self, db):
        from app.services import earnings

        rig, account = self.setup(db)
        lan = IntegrationAccount(
            platform_id=imports.platform_id_for(db, "lan"), label="Miner A", config={}
        )
        db.add(lan)
        db.flush()
        self.speed(db, rig, lan, "90000000000000")
        self.speed(db, rig, account, "80000000000000")  # the pool's figure, share luck and all
        info = {"net_hashrate": 4.1e18, "block_time": 600, "block_reward": 3.125, "fee": 0.03}
        self.raw(db, account, "pool-info", info)
        row = earnings.device_earnings(db, rig, utcnow())
        assert row["hashrate"]["source"] == "machine"
        coin = D("90000000000000") / D("4.1E+18") * 144 * D("3.125") * D("0.97")
        assert row["expected"]["usd"] == (coin * 280).quantize(D("0.01"))
        # Nothing measured yet: the expected figure stands in, and says so.
        assert row["basis"] == "expected" and row["per_day"] == row["expected"]["usd"]

    def test_stale_network_data_gives_no_check_and_a_shared_wallet_counts_its_own_miner(self, db):
        from app.services import earnings

        rig, account = self.setup(db)
        self.speed(db, rig, account, "90000000000000")
        info = {"net_hashrate": 4.1e18, "block_time": 600, "block_reward": 3.125, "fee": 0.03}
        self.raw(db, account, "pool-info", info, at=utcnow() - timedelta(days=2))
        assert earnings.device_earnings(db, rig, utcnow())["expected"] is None
        # Another machine's miner on the same wallet: each machine is valued by its own miner.
        other = device(db, name="Second")
        link(db, other, account, "worker2", PlatformRole.MINING)
        self.raw(db, account, "pool-info", info)
        coin = D("90000000000000") / D("4.1E+18") * 144 * D("3.125") * D("0.97")
        got = earnings.device_earnings(db, rig, utcnow())["expected"]
        assert got["usd"] == (coin * 280).quantize(D("0.01"))
        assert earnings.device_earnings(db, other, utcnow())["expected"] is None  # not seen yet

    def test_every_miner_of_a_machine_counts_at_its_own_hashrate(self, db):
        """The owner, 2026-12-10: «حسب كم يعطي هاشريت». A machine's daily figure adds each of its
        miners at the hashrate the pool sees from it: one that started an hour ago counts at its
        latest, one the pool stopped seeing adds nothing."""
        from app.services import earnings

        rig, account = self.setup(db)
        self.speed(db, rig, account, "90000000000000")  # worker1, all day
        link(db, rig, account, "worker2", PlatformRole.MINING)
        link(db, rig, account, "old", PlatformRole.MINING)
        now = utcnow()
        for minutes, worker, hs in ((40, "worker2", "60000000000000"),
                                    (10, "worker2", "60000000000000"),
                                    (300, "old", "50000000000000")):  # last seen 5 hours ago
            db.add(DeviceStatusSnapshot(
                integration_account_id=account.id, external_id=worker, device_id=rig.id,
                captured_at=now - timedelta(minutes=minutes), state=OperatingState.RUNNING,
                online=True, hashrate=D(hs), hashrate_unit="H/s"))
        info = {"net_hashrate": 4.1e18, "block_time": 600, "block_reward": 3.125, "fee": 0.03}
        self.raw(db, account, "pool-info", info)
        row = earnings.device_earnings(db, rig, now)

        def usd(hs):
            return (D(hs) / D("4.1E+18") * 144 * D("3.125") * D("0.97") * 280).quantize(
                D("0.01"))

        assert row["expected"]["usd"] == usd("90000000000000") + usd("60000000000000")
        assert row["hashrate"]["hs"] == D("150000000000000")
        assert {w["worker"]: w["usd"] for w in row["expected"]["workers"]} == {
            "worker1": usd("90000000000000"), "worker2": usd("60000000000000"),
            "old": D("0.00")}
        assert row["basis"] == "expected" and row["per_day"] == row["expected"]["usd"]

    def test_the_owners_figure_is_the_last_resort(self, db):
        from app.services import earnings

        rig, _account = self.setup(db)
        rate(db, rig, mining_estimate_usd_per_hour=D("2.9") / 24)
        row = earnings.device_earnings(db, rig, utcnow())
        assert row["basis"] == "owner" and row["per_day"] == D("2.90")


class TestRentalReceived:
    def test_a_days_worth_of_what_reached_the_wallet(self, db):
        from app.models import Rental
        from app.models.common import RentalEvidence, RentalStatus
        from app.services import project
        from tests.test_accounting import revenue

        rig = device(db, name="RTX 3090")
        now = utcnow()

        def rental(source, hours):
            r = Rental(
                platform_id=imports.platform_id_for(db, "clore"),
                source_record_id=source,
                device_id=rig.id,
                started_at=now - timedelta(hours=hours),
                status=RentalStatus.ACTIVE,
                evidence=RentalEvidence.OBSERVED,
            )
            db.add(r)
            db.flush()
            return r

        active = rental("r-active", 30)
        for hours_ago, usd in ((1, "1.5"), (12, "1.5"), (26, "9")):  # the last is too old
            revenue(
                db,
                rig,
                stream=RevenueStream.RENTAL,
                start=now - timedelta(hours=hours_ago, minutes=15),
                end=now - timedelta(hours=hours_ago),
                gross=usd,
                usd_net_amount=D(usd),
            )
        got = project.rental_received(db, active, now)
        assert got == {"received_per_day_usd": D("3.00"), "received_hours": D("24.0")}
        young = rental("r-young", 1)
        assert project.rental_received(db, young, now)["received_per_day_usd"] is None


class TestAsicOnKryptex:
    def test_an_example_typed_in_place_of_an_address_is_refused(self, db):
        from app.cli import add_miner

        with pytest.raises(ValueError, match="wallet address"):
            add_miner(db, "bch", "عنوان_المحفظة", "worker1", "Miner A")

    def test_income_entered_by_hand_stays_counted_once_the_pool_is_read(self, db):
        from app.cli import add_miner
        from app.models.common import DeviceType, MiningRecognition
        from app.services import accounting
        from app.services import devices as device_service
        from app.services.audit import AuditContext

        miner = device(db, name="Miner A")
        miner.device_type = DeviceType.ASIC
        device_service.add_rate(
            db,
            AuditContext(None, None, "t"),
            miner,
            effective_from=date(2000, 1, 1),
            mining_recognition=MiningRecognition.MANUAL,
        )
        pid = imports.platform_id_for(db, "manual")
        db.add(
            RevenueRecord(
                platform_id=pid,
                source_record_id="m",
                device_id=miner.id,
                stream=RevenueStream.MINING,
                nature=RevenueNature.ACTUAL,
                source=RevenueSource.MANUAL_ADJUSTMENT,
                period_start=NOW,
                period_end=NOW,
                currency="USD",
                gross_amount=D("2.91"),
                net_amount=D("2.91"),
                usd_net_amount=D("2.91"),
            )
        )
        db.flush()
        add_miner(db, "bch", "qqexampleexampleexampleexampleexample000", "worker1", "Miner A")
        day = accounting.business_today(db)
        rows = accounting.compute_day(db, NOW.date(), NOW)
        row = next(r for r in rows if r.device_id == miner.id)
        assert day >= NOW.date() and row.mining_revenue_actual == D("2.91")

    def test_a_machine_with_its_own_wallet_is_listed_on_its_side_and_pool_income_counts(self, api):
        from app.cli import add_miner
        from app.models.common import DeviceType, MiningRecognition
        from app.services import settings as cfg_service

        client = logged_in(api, Role.ADMIN)
        with api.session() as s:
            asic = device(s, name="Miner A")
            asic.device_type = DeviceType.ASIC
            s.commit()
            asic_id = asic.id
        day = (utcnow() - timedelta(days=3)).date().isoformat()
        body = {"device_id": asic_id, "day": day, "amount": "2.9", "currency": "USD"}
        assert client.post("/api/mining/manual", json=body).status_code == 201
        with api.session() as s:
            add_miner(s, "bch", "bitcoincash:qtest", "worker1", "Miner A")
            today = (utcnow()).date()
            rate = cfg_service.device_rate_on(s, asic_id, today + timedelta(days=1))
            assert rate.mining_recognition is MiningRecognition.PLATFORM_REPORTED
        accounts = client.get("/api/mining/summary").json()["accounts"]
        assert [(a["coin"], a["side"]) for a in accounts] == [("BCH", "asic")]


class TestMarket:
    def source(self, responses):
        def handle(_request):
            return responses.pop(0)

        return httpx.MockTransport(handle)

    def test_exact_figures_cached_for_a_minute_then_kept_when_the_source_fails(self):
        from app.api import project as api

        api._market.update(coins={}, fetched_at=None)
        good = httpx.Response(
            200,
            json={
                "clore-ai": {
                    "usd": 0.0015656659752319572,
                    "usd_24h_change": -1.25,
                    "last_updated_at": 1793442233,
                },
                "pearl-2": {"usd": 1.4790268793, "last_updated_at": 1793442233},
            },
        )
        down = httpx.Response(404, text="down")
        transport = self.source([good, down])
        coins = api.market_prices(NOW, transport)["coins"]
        assert coins["CLORE"]["usd"] == D("0.0015656659752319572")
        assert coins["CLORE"]["change_24h"] == D("-1.25") and coins["CLORE"]["stale"] is False
        assert coins["PRL"]["usd"] == D("1.4790268793") and coins["PRL"]["change_24h"] is None
        # Within the minute there's no call: an empty source would raise if there were.
        soon = api.market_prices(NOW + timedelta(seconds=30), transport)
        assert soon["coins"]["PRL"]["stale"] is False
        later = api.market_prices(NOW + timedelta(seconds=61), transport)["coins"]
        assert later["CLORE"]["usd"] == D("0.0015656659752319572")
        assert later["CLORE"]["stale"] is True and later["PRL"]["stale"] is True
        api._market.update(coins={}, fetched_at=None)


class TestKryptexBchAddress:
    def test_the_prefix_is_added_for_the_api_only_when_missing(self):
        asked = []

        def answer(request):
            asked.append(request.url.raw_path.decode())
            return httpx.Response(200, json={"total": 0})

        with httpx.Client(transport=httpx.MockTransport(answer)) as http:
            for coin, address in (("bch", "qabc"), ("bch", "bitcoincash:qabc"), ("prl", "prl1abc")):
                kryptex_api.KryptexClient(http, coin, address, lambda _s: None).balance()
        assert asked == [
            "/bch/api/v1/miner/balance/bitcoincash%3Aqabc",
            "/bch/api/v1/miner/balance/bitcoincash%3Aqabc",
            "/prl/api/v1/miner/balance/prl1abc",
        ]


class TestKryptexPass:
    def setup_rig(self, db, recognition="platform_reported"):
        dev = device(db)
        rate(db, dev, mining_recognition=recognition)
        fake = Fake()
        run(db, fake, cfg=kryptex_cfg())
        account = kryptex_account(db)
        link(db, dev, account, "rig1", PlatformRole.MINING)
        fake.workers["results"][0]["last_share"] = (NOW + timedelta(minutes=59)).timestamp()
        run(db, fake, NOW + timedelta(hours=1), cfg=kryptex_cfg())
        return dev, fake, account

    def test_hourly_pool_reading_isnt_cut_short_by_clore_every_15_minutes(self, db):
        from app.services import devices as device_service

        dev = device(db)
        fake = Fake()
        fake.servers = [idle()]
        for minutes in (0, 15, 30, 45):
            run(db, fake, NOW + timedelta(minutes=minutes), cfg=kryptex_cfg())
        # Workers and balance every pass; the heavier history only once an hour.
        assert sum("/reward-chart/" in path for _h, path, _r in fake.calls) == 1
        assert sum("/workers/" in path for _h, path, _r in fake.calls) == 4
        assert device_service.current_snapshot(db, dev.id).state is OperatingState.RUNNING
        pnl = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == NOW.date())).one()
        assert pnl.mining_hours == D("0.7500")

    def test_a_rental_outranks_the_pools_word_that_it_is_mining(self, db):
        from app.services import devices as device_service

        dev = device(db)
        fake = Fake()
        fake.servers = [idle()]
        run(db, fake, cfg=kryptex_cfg())
        fake.servers, fake.config = [rented()], tenant()
        run(db, fake, NOW + timedelta(minutes=15), cfg=kryptex_cfg())
        assert device_service.current_snapshot(db, dev.id).state is OperatingState.RENTED

    def test_a_growing_pool_balance_counts_as_unconfirmed_mining(self, db):
        dev = device(db)
        fake = Fake()
        fake.servers = [idle()]
        balance = {"total": 0.1, "threshold": 1}
        fake.balance = balance
        run(db, fake, cfg=kryptex_cfg())
        assert not db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.HASHRATE_ESTIMATE)
        ).all()  # the first reading is only a starting point
        fake.balance = {"total": 0.35, "threshold": 1}
        run(db, fake, NOW + timedelta(minutes=15), cfg=kryptex_cfg())
        fake.balance = {"total": 0.05, "threshold": 1}  # a payout
        run(db, fake, NOW + timedelta(minutes=30), cfg=kryptex_cfg())
        row = db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.HASHRATE_ESTIMATE)
        ).one()
        assert row.nature is RevenueNature.ESTIMATE and row.net_amount == D("0.25")
        assert row.device_id == dev.id
        pnl = db.scalars(select(DailyDevicePnl).where(DailyDevicePnl.day == NOW.date())).one()
        assert pnl.mining_revenue_estimate > 0 and pnl.mining_revenue_actual == 0
        assert pnl.mining_revenue_unconfirmed == pnl.mining_revenue_estimate
        assert pnl.net_profit_actual > 0

    def test_a_real_worker_reply_is_read_correctly(self, db):
        """Shape copied from the live API: milliseconds, text hashrate, no `hashrate` field."""
        dev = device(db)
        fake = Fake()
        fake.workers = {
            "results": [
                {
                    "miner": "prl1abc",
                    "worker": "rig1",
                    "scheme": "pps",
                    "status": "online",
                    "coin": "prl",
                    "last_share": int((NOW - timedelta(minutes=2)).timestamp() * 1000),
                    "valid": 12,
                    "stale": 0,
                    "invalid": 0,
                    "avg_hashrate_24h": "1250999896491.8",
                    "avg_hashrate_30m": "70055994203541.04888888888889",
                    "agent": "SRBMiner-MULTI/3.8.0",
                },
            ]
        }
        run(db, fake, cfg=kryptex_cfg())
        assert kryptex_account(db).status is IntegrationStatus.OK
        snap = db.scalars(
            select(DeviceStatusSnapshot).where(DeviceStatusSnapshot.device_id == dev.id)
        ).one()
        assert snap.state is OperatingState.RUNNING and snap.hashrate_unit == "H/s"
        assert round(snap.hashrate) == D("70055994203541")

    def test_a_worker_connected_with_no_share_is_not_mining(self, db):
        dev = device(db)
        fake = Fake()
        fake.workers["results"][0].update(last_share=0, status="online", hashrate=None)
        fake.workers["results"][0]["avg_hashrate_30m"] = "0"
        run(db, fake, cfg=kryptex_cfg())
        assert (
            db.scalars(select(DeviceStatusSnapshot).where(DeviceStatusSnapshot.device_id == dev.id))
            .one()
            .state
            is OperatingState.STOPPED
        )

    def test_an_unreadable_reply_fails_that_account_and_not_the_pass(self, db):
        fake = Fake()
        fake.servers = [idle()]
        fake.workers["results"][0]["last_share"] = 10**30
        run(db, fake, cfg=kryptex_cfg())
        assert kryptex_account(db).status is IntegrationStatus.ERROR
        assert clore_account(db).status is IntegrationStatus.OK

    def test_add_miner_links_a_worker_to_a_new_machine_and_can_be_repeated(self, db):
        from app.cli import add_miner
        from app.services import settings as cfg_service

        rig = device(db)
        add_miner(db, "prl", "prl1abcdefghij", "rig3060", "Rig 3060", 130)
        add_miner(db, "prl", "prl1abcdefghij", "rig3060", "Rig 3060", 130)
        add_miner(db, "prl", "prl1zzzzzzzzzz", "rental1", rig.name)
        links = db.scalars(select(DevicePlatformLink)).all()
        assert sorted(x.external_id for x in links) == ["rental1", "rig3060"]
        pc = db.scalars(select(Device).where(Device.name == "Rig 3060")).one()
        assert cfg_service.device_rate_on(db, pc.id, NOW.date()).power_w_mining == 130
        with pytest.raises(ValueError, match="another device"):
            add_miner(db, "prl", "prl1abcdefghij", "rig3060", rig.name)

    def test_misplaced_readings_move_to_the_right_machine_and_keep_their_data(self, db):
        from app.cli import add_miner
        from app.models.common import TelemetrySource

        rig = device(db, name="Rig 3090")
        for name, minute in (("NVIDIA GeForce RTX 3090", 1), ("NVIDIA GeForce RTX 3060", 2)):
            db.add(
                TelemetryReading(
                    device_id=rig.id,
                    gpu_index=0,
                    measured_at=NOW + timedelta(minutes=minute),
                    source=TelemetrySource.AGENT,
                    power_w=D(100),
                    extra={"name": name},
                )
            )
        db.flush()
        add_miner(db, "prl", "prl1abcdefghij", "rig3060", "Rig 3060", 130, "RTX 3060")
        pc = db.scalars(select(Device).where(Device.name == "Rig 3060")).one()
        where = {r.extra["name"]: r.device_id for r in db.scalars(select(TelemetryReading))}
        assert where == {"NVIDIA GeForce RTX 3090": rig.id, "NVIDIA GeForce RTX 3060": pc.id}

    def test_add_miner_finds_the_rental_machine_whatever_it_is_called(self, db):
        from app.cli import add_miner

        fake = Fake()
        fake.servers = [{**idle(), "specs": {"gpu": "renamed later"}}]
        run(db, fake)
        rig = db.scalars(select(Device)).one()
        add_miner(db, "prl", "prl1abcdefghij", "rental1", "@rental")
        link = db.scalars(
            select(DevicePlatformLink).where(DevicePlatformLink.external_id == "rental1")
        ).one()
        assert link.device_id == rig.id
        assert db.scalar(select(func.count()).select_from(Device)) == 1

    def test_the_coins_on_the_owners_account_have_prices(self, db):
        from app.integrations import prices

        assert {"PRL", "BCH", "BSV"} <= set(prices.COIN_IDS)

    def test_reward_and_payout_are_not_counted_twice(self, db):
        """§18.13: same money at two stages; only the configured source is recognised."""
        dev, _fake, _a = self.setup_rig(db)
        rows = db.scalars(select(RevenueRecord)).all()
        assert {r.source for r in rows} == {
            RevenueSource.PLATFORM_REPORTED,
            RevenueSource.WALLET_PAYOUT,
        }
        total = db.scalar(
            select(func.sum(DailyDevicePnl.mining_revenue_actual)).where(
                DailyDevicePnl.device_id == dev.id
            )
        )
        # 0.5 coin at $2, spread over the UTC day, all inside the recomputed days.
        assert total == D("1.00000000")

    def test_repeat_pass_is_idempotent_and_growing_day_updates(self, db):
        _dev, fake, _a = self.setup_rig(db)
        before = db.scalar(select(func.count()).select_from(RevenueRecord))
        payouts = db.scalar(select(func.count()).select_from(Payout))
        fake.rewards = [{"date": "2026-10-29", "reward": 0.75}]
        run(db, fake, NOW + timedelta(hours=2), cfg=kryptex_cfg())
        assert db.scalar(select(func.count()).select_from(RevenueRecord)) == before
        assert db.scalar(select(func.count()).select_from(Payout)) == payouts == 1
        row = db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.PLATFORM_REPORTED)
        ).one()
        assert row.gross_amount == D("0.75") and row.usd_net_amount == D("1.5")

    def test_the_live_charts_millisecond_timestamps_are_read_and_the_network_is_kept(self, db):
        from app.models import PlatformSnapshot

        _dev, fake, account = self.setup_rig(db)
        midnight = datetime(2026, 10, 29, tzinfo=UTC)
        fake.rewards = [{"timestamp": int(midnight.timestamp() * 1000), "reward": 0.75}]
        run(db, fake, NOW + timedelta(hours=2), cfg=kryptex_cfg())
        row = db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.PLATFORM_REPORTED)
        ).one()
        assert row.period_start == midnight and row.gross_amount == D("0.75")
        info = db.scalars(
            select(PlatformSnapshot).where(
                PlatformSnapshot.integration_account_id == account.id,
                PlatformSnapshot.endpoint == "pool-info",
            )
        ).first()
        assert info.payload["block_time"] == 13

    def test_worker_state_and_stopped_alert(self, db):
        dev, fake, _a = self.setup_rig(db)
        snap = db.scalars(
            select(DeviceStatusSnapshot)
            .where(DeviceStatusSnapshot.device_id == dev.id)
            .order_by(DeviceStatusSnapshot.captured_at.desc())
        ).first()
        assert snap.state is OperatingState.RUNNING
        client = logged_in_rule(db, AlertKind.MINING_STOPPED, dev)
        assert client
        fake.workers = {
            "results": [{"worker": "rig1", "hashrate": 0, "last_share": NOW.timestamp() - 86400}]
        }
        run(db, fake, NOW + timedelta(hours=2), cfg=kryptex_cfg())
        assert (
            db.scalar(
                select(func.count())
                .select_from(Alert)
                .where(Alert.kind == AlertKind.MINING_STOPPED, Alert.resolved_at.is_(None))
            )
            == 1
        )

    def test_a_worker_with_no_shares_alerts_without_a_rule_and_asks_for_a_restart(self, db):
        from app.services import alerts

        dev, fake, _a = self.setup_rig(db)
        assert alerts.miner_stalled(db, dev, NOW + timedelta(minutes=5)) is False
        fake.workers = {"results": [{"worker": "rig1", "hashrate": 0, "last_share": 0}]}
        stopped_at = NOW + timedelta(hours=2)
        run(db, fake, stopped_at, cfg=kryptex_cfg())
        open_alerts = select(func.count()).select_from(Alert).where(
            Alert.kind == AlertKind.MINING_STOPPED, Alert.resolved_at.is_(None)
        )
        assert db.scalar(open_alerts) == 1
        assert alerts.miner_stalled(db, dev, stopped_at) is True
        # The pool hasn't been read for too long to say anything.
        assert alerts.miner_stalled(db, dev, stopped_at + timedelta(hours=2)) is False
        # The owner stopped it from the panel: no restart, and the alert goes.
        dev.mining_wanted = False
        assert alerts.miner_stalled(db, dev, stopped_at) is False
        alerts.evaluate(db, stopped_at)
        assert db.scalar(open_alerts) == 0

    def test_stopped_worker_doesnt_mark_a_rental_host_as_down(self, db):
        dev, fake, account = self.setup_rig(db)
        fake.servers = [idle()]
        run(db, fake, NOW + timedelta(hours=2), cfg=kryptex_cfg())
        link(db, dev, clore_account(db), "srv-1", PlatformRole.RENTAL)
        fake.workers = {"results": [{"worker": "rig1", "hashrate": 0, "last_share": 0}]}
        run(db, fake, NOW + timedelta(hours=3), cfg=kryptex_cfg())
        snap = db.scalars(
            select(DeviceStatusSnapshot)
            .where(DeviceStatusSnapshot.device_id == dev.id)
            .order_by(DeviceStatusSnapshot.captured_at.desc())
        ).first()
        assert snap.state is OperatingState.LISTED


def logged_in_rule(db, kind, dev):
    from app.models import AlertRule

    db.add(AlertRule(kind=kind, device_id=dev.id))
    db.flush()
    return True


class TestPrices:
    def test_rates_record_their_source_and_history_is_loaded_once(self, db):
        fake = Fake()
        run(db, fake, cfg=kryptex_cfg())
        rows = db.scalars(select(FxRate).where(FxRate.base == "ETC")).all()
        assert all(r.source == "coingecko" for r in rows) and len(rows) == 33
        run(db, fake, NOW + timedelta(hours=1), cfg=kryptex_cfg())
        assert db.scalar(select(func.count()).select_from(FxRate).where(FxRate.base == "ETC")) == 34

    def test_price_source_down_leaves_usd_empty_then_revalues(self, db):
        fake = Fake()
        original = fake.__call__

        def no_prices(request):
            if request.url.host == "api.coingecko.com":
                return httpx.Response(503, text="down")
            return original(request)

        sync.run_pass(
            db,
            kryptex_cfg(),
            transport=httpx.MockTransport(no_prices),
            now=NOW,
            sleep=lambda _s: None,
        )
        row = db.scalars(
            select(RevenueRecord).where(RevenueRecord.source == RevenueSource.PLATFORM_REPORTED)
        ).one()
        assert row.usd_net_amount is None
        run(db, fake, NOW + timedelta(hours=1), cfg=kryptex_cfg())
        assert row.usd_net_amount == D("1.0")


CSV = "When,Earned,Fee,Coin\n2026-10-20,100,10,USD\n2026-10-21,50.5,0,USD\n"
MAP = imports.Mapping(date="When", amount="Earned", fee="Fee", currency="Coin")


class TestCsv:
    def test_import_twice_adds_once_and_replaces_estimates(self, db):
        dev = device(db)
        pid = imports.platform_id_for(db, "clore")
        rec = RevenueRecord(
            platform_id=pid,
            source_record_id="e1",
            device_id=dev.id,
            stream=RevenueStream.RENTAL,
            nature=RevenueNature.ESTIMATE,
            source=RevenueSource.RENTAL_SNAPSHOT_ESTIMATE,
            period_start=datetime(2026, 10, 20, 5, tzinfo=UTC),
            period_end=datetime(2026, 10, 20, 6, tzinfo=UTC),
            currency="USD",
            gross_amount=D(1),
            net_amount=D(1),
        )
        db.add(rec)
        db.flush()
        parsed = imports.parse(db, CSV, MAP, pid, dev.id)
        assert len(parsed.rows) == 2 and not parsed.errors
        result = imports.commit(db, parsed, pid, dev.id, RevenueStream.RENTAL, None)
        assert result["imported"] == 2 and result["estimates_replaced"] == 1
        assert rec.superseded_by_id is not None
        again = imports.parse(db, CSV, MAP, pid, dev.id)
        assert again.duplicates == 2 and not again.rows

    def test_ambiguous_dates_are_refused(self, db):
        dev = device(db)
        pid = imports.platform_id_for(db, "clore")
        parsed = imports.parse(db, "When,Earned,Fee,Coin\n03/04/2026,1,0,USD\n", MAP, pid, dev.id)
        assert not parsed.rows and "YYYY-MM-DD" in parsed.errors[0]["error"]

    def test_missing_column_is_refused(self, db):
        with pytest.raises(imports.ImportError_):
            imports.parse(db, "a,b\n1,2\n", MAP, 1, 1)


class TestApi:
    def test_viewer_sees_status_without_secrets(self, api):
        client = logged_in(api, role=Role.VIEWER)
        data = client.get("/api/sync/status").json()
        assert data["last_success_at"] is None and data["accounts"] == 0

    def test_only_admin_adds_accounts(self, api):
        viewer = logged_in(api, role=Role.VIEWER)
        assert (
            viewer.post(
                "/api/integrations/kryptex", json={"coin": "etc", "address": "0xabc"}
            ).status_code
            == 403
        )

    def test_account_validation_rejects_path_tricks(self, api):
        admin = logged_in(api, role=Role.ADMIN)
        assert (
            admin.post(
                "/api/integrations/kryptex", json={"coin": "etc", "address": "../../x"}
            ).status_code
            == 422
        )

    def test_manual_rental_duplicate_refused_and_hours_counted(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        body = {
            "device_id": dev_id,
            "started_at": "2026-10-01T00:00:00+03:00",
            "ended_at": "2026-10-01T05:30:00+03:00",
            "reference": "A1",
            "revenue_usd": "12.50",
        }
        assert client.post("/api/rentals", json=body).status_code == 201
        assert client.post("/api/rentals", json=body).status_code == 409
        with api.session() as s:
            assert s.scalar(select(func.count()).select_from(Rental)) == 1
        listed = client.get("/api/rentals").json()["rentals"]
        assert listed[0]["actual_usd"] == "12.50000000" and listed[0]["evidence"] == "manual"

    def test_rental_end_before_start_refused(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        assert (
            client.post(
                "/api/rentals",
                json={
                    "device_id": dev_id,
                    "started_at": "2026-10-02T00:00:00+00:00",
                    "ended_at": "2026-10-01T00:00:00+00:00",
                },
            ).status_code
            == 422
        )

    def test_telemetry_needs_a_token_and_triggers_heat_alert(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        payload = {
            "gpus": [
                {
                    "index": 0,
                    "temp_c": "91.0",
                    "power_w": "300.5",
                    "name": "RTX 3090",
                    "fan_percent": "70",
                    "utilization_percent": "99",
                }
            ]
        }
        assert api.client.post("/api/telemetry", json=payload).status_code == 401
        assert (
            api.client.post(
                "/api/telemetry", json=payload, headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )
        set_action_password(client)
        token = client.post(
            f"/api/devices/{dev_id}/agent-token", json={"password": ACTION_PASSWORD}
        ).json()["token"]
        rule = client.post("/api/alert-rules", json={"kind": "temperature_high", "threshold": "85"})
        assert rule.status_code == 201
        headers = {"Authorization": f"Bearer {token}"}
        assert api.client.post("/api/telemetry", json=payload, headers=headers).status_code == 202
        open_alerts = client.get("/api/alerts").json()
        assert len(open_alerts) == 1 and open_alerts[0]["kind"] == "temperature_high"
        with api.session() as s:
            assert s.scalar(select(func.count()).select_from(TelemetryReading)) == 1
        cool = {"gpus": [{"index": 0, "temp_c": "60.0"}], "internet": False}
        assert api.client.post("/api/telemetry", json=cool, headers=headers).status_code == 202
        with api.session() as s:
            latest = s.scalars(select(TelemetryReading).order_by(
                TelemetryReading.measured_at.desc())).first()
            assert latest.extra == {"internet": False}  # kept, so the run-time count leaves it out
        assert client.get("/api/alerts").json() == []
        mon = client.get("/api/monitoring").json()["devices"][0]
        assert mon["gpus"][0]["temp_c"] == "60.0" and mon["telemetry_fresh"] is True

    def test_monitoring_lists_the_installed_card_models(self, api):
        """The machines table names the cards from the inventory, so it still can when no
        reading has come in: removed cards and cards of unknown model are left out."""
        from datetime import date as _date

        from app.models import DeviceGpu, GpuModel
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            m3090 = s.scalars(select(GpuModel).where(GpuModel.model_name == "RTX 3090")).first()
            m4090 = s.scalars(select(GpuModel).where(GpuModel.model_name == "RTX 4090")).first()
            s.add_all([
                DeviceGpu(device_id=dev.id, slot=1, gpu_model_id=m4090.id),
                DeviceGpu(device_id=dev.id, slot=0, gpu_model_id=m3090.id),
                DeviceGpu(device_id=dev.id, slot=2, gpu_model_id=m3090.id,
                          removed_on=_date(2026, 1, 1)),
                DeviceGpu(device_id=dev.id, slot=3),
            ])
            s.commit()
        mon = client.get("/api/monitoring").json()["devices"][0]
        assert mon["cards"] == ["RTX 3090", "RTX 4090"]

    def test_rotating_a_token_cancels_the_old_one(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        url = f"/api/devices/{dev_id}/agent-token"
        set_action_password(client)
        old = client.post(url, json={"password": ACTION_PASSWORD}).json()["token"]
        # A stray click or a wrong password changes nothing: the machine keeps its token.
        assert client.post(url).status_code == 422
        assert client.post(url, json={"password": "not-it"}).status_code == 400
        assert (
            api.client.post(
                "/api/telemetry", json={"gpus": []}, headers={"Authorization": f"Bearer {old}"}
            ).status_code
            == 202
        )
        client.post(url, json={"password": ACTION_PASSWORD})
        assert (
            api.client.post(
                "/api/telemetry", json={"gpus": []}, headers={"Authorization": f"Bearer {old}"}
            ).status_code
            == 401
        )

    def test_mining_can_only_be_switched_with_the_owners_own_password(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
            token = "agent-token-for-this-test"  # noqa: S105
            import hashlib

            s.get(Device, dev_id).agent_token_hash = hashlib.sha256(token.encode()).hexdigest()
            s.commit()
        url = f"/api/devices/{dev_id}/mining"
        assert client.post(url, json={"run": False, "password": PW}).status_code == 409  # none set
        put = {"X-CSRF-Token": client.csrf}
        wrong = {"account_password": "not-it", "new_password": "a-long-control-password-1"}
        assert client.http.put("/api/control/password", json=wrong, headers=put).status_code == 400
        assert client.get("/api/control/status").json()["password_set"] is False
        good = {"account_password": PW, "new_password": "a-long-control-password-1"}
        assert client.http.put("/api/control/password", json=good, headers=put).status_code == 200
        assert client.get("/api/control/status").json()["password_set"] is True
        assert client.post(url, json={"run": False, "password": PW}).status_code == 400  # login's
        ok = client.post(url, json={"run": False, "password": "a-long-control-password-1"})
        assert ok.status_code == 200
        reading = api.client.post(
            "/api/telemetry",
            json={"gpus": [{"index": 0, "temp_c": "60"}]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert reading.json()["mining"] is False
        assert client.get("/api/monitoring").json()["devices"][0]["mining_wanted"] is False
        assert "control_password_hash" not in str(client.get("/api/auth/me").json())

    def test_a_viewer_cant_switch_mining(self, api):
        viewer = logged_in(api, role=Role.VIEWER)
        response = viewer.post("/api/devices/1/mining", json={"run": False, "password": "x"})
        assert response.status_code == 403

    def test_the_wallet_belongs_to_the_rented_machines_project(self, db):
        from app.services import project
        from app.services.sync import SYSTEM_CTX

        fake = Fake()
        fake.servers = [idle()]
        run(db, fake)
        rig = db.scalars(select(Device)).one()
        other = device(db, name="Rig 3060")
        first = project.save_project(
            db, SYSTEM_CTX, None, "3090", [{"name": "A", "amount_usd": "1"}], [rig.id], []
        )
        project.save_project(
            db, SYSTEM_CTX, None, "3060", [{"name": "B", "amount_usd": "1"}], [other.id], []
        )
        assert project.overview(db)["wallet_project_id"] == first.id

    def test_csv_preview_then_commit_needs_clean_rows(self, api):
        client = logged_in(api, role=Role.ADMIN)
        with api.session() as s:
            dev = device(s)
            s.commit()
            dev_id = dev.id
        body = {
            "csv_text": CSV,
            "device_id": dev_id,
            "mapping": {"date": "When", "amount": "Earned", "fee": "Fee", "currency": "Coin"},
        }
        preview = client.post("/api/imports/revenue/preview", json=body).json()
        assert preview["new_rows"] == 2 and preview["net_by_currency"]["USD"] == "140.5"
        assert client.post("/api/imports/revenue/commit", json=body).json()["imported"] == 2
        bad = {**body, "csv_text": "When,Earned,Fee,Coin\nnot-a-date,1,0,USD\n"}
        assert client.post("/api/imports/revenue/commit", json=bad).status_code == 422


from app.integrations.kryptex import pool_exists as REAL_POOL_EXISTS  # noqa: E402


class TestKryptexCoin:
    """A coin Kryptex runs no pool for ("prl-mine", 2026-12-02: every read HTTP 502) is refused
    when the account is added, and a wrong coin can be corrected in place."""

    def test_pool_exists_reads_once_and_tells_no_pool_from_no_answer(self):
        real = REAL_POOL_EXISTS  # the autouse fixture replaces the module's copy
        for code, expected in ((200, True), (502, False), (404, False), (403, None), (429, None)):
            calls = []

            def answer(request, code=code, calls=calls):
                calls.append(request.url.path)
                return httpx.Response(code, json={})

            with httpx.Client(transport=httpx.MockTransport(answer)) as http:
                got = real(http, "PRL-MINE")
            assert got is expected and calls == ["/prl-mine/api/v1/pool/info"]

        def down(_request):
            raise httpx.ConnectError("no route")

        with httpx.Client(transport=httpx.MockTransport(down)) as http:
            assert real(http, "prl") is None

    def test_adding_a_coin_with_no_pool_is_refused(self, api, monkeypatch):
        from app.integrations import kryptex

        monkeypatch.setattr(kryptex, "pool_exists", lambda _http, coin: coin != "prl-mine")
        admin = logged_in(api, role=Role.ADMIN)
        bad = admin.post("/api/integrations/kryptex",
                         json={"coin": "prl-mine", "address": "prl1x"})
        assert (bad.status_code, bad.json()["detail"]) == (422, "kryptex_no_pool")
        assert admin.post("/api/integrations/kryptex",
                          json={"coin": "prl", "address": "prl1x"}).status_code == 201

    def test_a_wrong_coin_is_corrected_in_place(self, api, monkeypatch):
        from app.integrations import kryptex

        admin = logged_in(api, role=Role.ADMIN)
        added = admin.post("/api/integrations/kryptex",
                           json={"coin": "prl-mine", "address": "prl1pexample7"}).json()
        with api.session() as s:
            row = s.get(IntegrationAccount, added["id"])
            row.status, row.last_error = IntegrationStatus.ERROR, "unavailable: HTTP 502"
            s.commit()
        monkeypatch.setattr(kryptex, "pool_exists", lambda _http, coin: coin in ("prl", "etc"))
        assert admin.post(f"/api/integrations/{added['id']}/coin",
                          json={"coin": "xyz"}).status_code == 422
        fixed = admin.post(f"/api/integrations/{added['id']}/coin", json={"coin": "prl"})
        assert fixed.status_code == 200, fixed.text
        got = fixed.json()
        assert got["coin"] == "prl" and got["label"] == "PRL prl1pexamp"
        assert got["status"] == "not_configured" and got["last_error"] is None
        assert got["address"] == "prl1pexample7"
        # a second account with that coin and address can't be made the same
        other = admin.post("/api/integrations/kryptex",
                           json={"coin": "etc", "address": "prl1pexample7"}).json()
        assert admin.post(f"/api/integrations/{other['id']}/coin",
                          json={"coin": "prl"}).status_code == 409


class TestMovedRig:
    """A rig moved to a new pool address keeps its worker name (the owner, 2026-12-02): the new
    address's worker links itself to that rig, as long as exactly one rig has that name."""

    def accounts(self, db, *coins):
        pid = imports.platform_id_for(db, "kryptex")
        out = []
        for i, coin in enumerate(coins):
            a = IntegrationAccount(platform_id=pid, label=f"{coin.upper()} a{i}",
                                   config={"coin": coin, "address": f"a{i}"})
            db.add(a)
            out.append(a)
        db.flush()
        return out

    def link(self, db, account, dev, worker="rental1"):
        db.add(DevicePlatformLink(device_id=dev.id, integration_account_id=account.id,
                                  role=PlatformRole.MINING, external_id=worker,
                                  active_from=NOW.date() - timedelta(days=10)))
        db.flush()

    def test_the_new_address_follows_the_worker_name(self, db):
        old, new, other = self.accounts(db, "prl", "prl", "xmr")
        device(db, name="A")
        rig = device(db, name="3080")
        self.link(db, old, rig)
        assert sync.auto_link(db, new, "rental1", PlatformRole.MINING, "rental1", NOW) == rig.id
        made = db.scalars(select(DevicePlatformLink).where(
            DevicePlatformLink.integration_account_id == new.id)).one()
        assert made.device_id == rig.id and made.external_id == "rental1"
        # another coin's address doesn't follow it; several devices wait for the owner
        assert sync.auto_link(db, other, "rental1", PlatformRole.MINING, "rental1", NOW) is None

    def test_two_rigs_with_the_name_wait_for_the_owner(self, db):
        one, two, new = self.accounts(db, "prl", "prl", "prl")
        a, b = device(db, name="A"), device(db, name="B")
        self.link(db, one, a)
        self.link(db, two, b)
        assert sync.auto_link(db, new, "rental1", PlatformRole.MINING, "rental1", NOW) is None


def test_each_account_says_its_side_and_whether_it_is_in_use_and_can_be_removed(api):
    """The owner, 2026-12-13: «اضيف تحديد الي اريد حذفه وبشكل تلقائي يخبرني الي استعمله والي ما
    استعمله» and each side its own platform links."""
    client = logged_in(api, Role.ADMIN)
    with api.session() as s:
        kryptex = imports.platform_id_for(s, "kryptex")
        rig = Device(name="Rig-Use", device_type=DeviceType.GPU_RIG)
        asic = Device(name="S21-Use", device_type=DeviceType.ASIC)
        s.add_all([rig, asic])
        s.flush()
        used = IntegrationAccount(platform_id=kryptex, label="PRL used", config={})
        bch = IntegrationAccount(platform_id=kryptex, label="BCH used", config={})
        idle = IntegrationAccount(platform_id=kryptex, label="PRL idle", config={})
        old = IntegrationAccount(platform_id=kryptex, label="PRL old", config={})
        s.add_all([used, bch, idle, old])
        s.flush()
        s.add_all([
            DevicePlatformLink(device_id=rig.id, integration_account_id=used.id,
                               role=PlatformRole.MINING, external_id="w1",
                               active_from=date(2026, 11, 1)),
            DevicePlatformLink(device_id=asic.id, integration_account_id=bch.id,
                               role=PlatformRole.MINING, external_id="s21",
                               active_from=date(2026, 11, 1)),
            RevenueRecord(platform_id=kryptex, integration_account_id=old.id,
                          source_record_id="old:1", device_id=rig.id,
                          stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
                          source=RevenueSource.PLATFORM_REPORTED,
                          period_start=utcnow() - timedelta(days=40),
                          period_end=utcnow() - timedelta(days=40), currency="PRL",
                          gross_amount=D(1), fee_amount=D(0), net_amount=D(1))])
        s.commit()
        ids = {"used": used.id, "bch": bch.id, "idle": idle.id, "old": old.id}
    rows = {a["label"]: a for a in client.get("/api/integrations").json()}
    assert (rows["PRL used"]["sides"], rows["PRL used"]["used"]) == (["gpu"], True)
    assert rows["PRL used"]["machines"] == ["Rig-Use"]
    assert (rows["BCH used"]["sides"], rows["BCH used"]["used"]) == (["asic"], True)
    assert (rows["PRL idle"]["used"], rows["PRL idle"]["used_why"]) == (False, "none")
    # Its old income tells the side; forty days of nothing say it isn't used.
    assert (rows["PRL old"]["sides"], rows["PRL old"]["used"]) == (["gpu"], False)

    done = client.post("/api/integrations/remove", json={"ids": [ids["idle"], ids["old"]]})
    assert done.status_code == 200, done.text
    assert done.json() == {"deleted": [ids["idle"]], "hidden": [ids["old"]]}
    left = {a["label"] for a in client.get("/api/integrations").json()}
    assert "PRL idle" not in left and "PRL old" not in left and "PRL used" in left
    with api.session() as s:
        assert s.get(IntegrationAccount, ids["idle"]) is None
        kept = s.get(IntegrationAccount, ids["old"])
        assert kept is not None and kept.is_enabled is False  # its past stays in the books
