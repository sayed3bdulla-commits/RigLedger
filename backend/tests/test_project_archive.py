"""Archiving and deleting a project (R4-K, the owner 2026-12-18): a card sold, thrown away or
broken. Archived, it leaves every current figure from that day and can be restored; deleted, it
stays marked wherever money is owed on it and leaves every list once nothing is. Its money is
never lost: what it earned stays in its days and months, a paid month never changes.

The world: one rig with two cards; card A is project "A card" (X 600, Y 400), card B is project
"B card" (Z 100). Rows on 20 and 25 November (a paid month for X) and on 5 and 9 December; today
is 10 December 2026; electricity unpaid."""

from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.timeutil import utcnow
from app.models import (
    AuditLog,
    DailyDevicePnl,
    Device,
    DeviceGpu,
    DevicePlatformLink,
    IntegrationAccount,
    Partner,
    PartnerAllocation,
    Project,
)
from app.models.common import DistributionNature, PlatformRole, Role, WithdrawalKind
from app.services import (
    accounting,
    cards,
    distribution,
    dues,
    electricity,
    home,
    invoice,
    invoice_pdf,
    overview,
    project,
    reports,
    salad,
)
from tests.test_accounting import CTX, device, platform_id
from tests.test_auth_api import TestActionPassword, logged_in
from tests.test_home import cards_of, pnl

pytestmark = pytest.mark.integration

TODAY = date(2026, 12, 10)
DAYS = (date(2026, 11, 20), date(2026, 11, 25), date(2026, 12, 5), date(2026, 12, 9))


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(accounting, "business_today", lambda _db: TODAY)


def build(db):
    rig = device(db, "Rig", cards=2)
    a, b = cards_of(db, rig)
    a.uuid, b.uuid = "GPU-aaaa", "GPU-bbbb"
    db.flush()
    pa = project.save_project(db, CTX, None, "A card", [{"name": "X", "amount_usd": "600"},
                                                        {"name": "Y", "amount_usd": "400"}],
                              [], [a.id])
    pb = project.save_project(db, CTX, None, "B card", [{"name": "Z", "amount_usd": "100"}],
                              [], [b.id])
    db.execute(PartnerAllocation.__table__.delete())
    for day in DAYS:
        pnl(db, rig, day, mining="10", elec="2", kwh_m="20")
        distribution.distribute_day(db, day, "allocate")
    ids = {n: db.scalars(select(Partner.id).where(Partner.name == n)).one() for n in "XYZ"}
    # X's November is paid.
    dues.pay_month(db, CTX, "gpu", ids["X"], "2026-11")
    return SimpleNamespace(rig=rig, a=a, b=b, pa=pa, pb=pb, ids=ids)


def statement(db, preset="all"):
    first, last = reports.resolve_period(db, preset, None, None)
    out = project.partners_statement(db, "gpu", first, last)
    if preset == "this_month":
        dues.month_view(db, "gpu", "2026-12", out)
    return out


def rows(st):
    return {p["id"]: p for p in st["partners"]}


def months(db, pid):
    return {k: (r["status"], r["due_usd"], r["paid_usd"])
            for k, r in dues.partner_months(db, "gpu")[pid].items()}


class TestArchive:
    def test_it_leaves_the_current_figures_and_keeps_its_money(self, db, today):
        w = build(db)
        before_all, before_month = statement(db), statement(db, "this_month")
        x_months = months(db, w.ids["X"])
        assert x_months["2026-11"][0] == "paid"
        due_before = electricity.month_and_due(db, "gpu")["bill_due_usd"]

        project.archive(db, CTX, w.pa)
        db.refresh(w.a)
        assert w.pa.archived_at is not None and w.pa.deleted_at is None
        assert w.a.removed_on == TODAY  # out of the books from today
        assert db.get(Device, w.rig.id).archived_at is None  # card B still works in it

        # The capital list, its total and the recovery: card B only.
        page = project.overview(db, "gpu")
        assert [p["id"] for p in page["projects"]] == [w.pb.id]
        assert page["capital_usd"] == 100 and page["archived_count"] == 1
        (kept,) = project.archived(db, "gpu")["projects"]
        assert (kept["id"], kept["deleted_at"]) == (w.pa.id, None)
        assert kept["archived_at"] is not None
        assert [c["id"] for c in kept["archived_cards"]] == [w.a.id]
        hero = overview.overview(db, "gpu", None, utcnow())["hero"]
        assert hero["recovery"]["capital"] == 100

        # Its money: every partner's net, paid and owed as before; capital out of the shares.
        after = statement(db)
        for pid in w.ids.values():
            for k in ("revenue", "electricity", "net", "paid", "owed"):
                assert rows(after)[pid][k] == rows(before_all)[pid][k], (pid, k)
        assert rows(after)[w.ids["X"]]["contributed"] == 0
        listed = {p["id"]: p for p in after["projects"]}
        assert listed[w.pa.id]["capital_usd"] == 0 and listed[w.pa.id]["archived_at"]
        assert listed[w.pb.id]["capital_usd"] == 100
        month = statement(db, "this_month")
        for pid in w.ids.values():
            assert rows(month)[pid]["net"] == rows(before_month)[pid]["net"]
        # A paid month never changes; the dues and the electricity still count it.
        assert months(db, w.ids["X"]) == x_months
        assert electricity.month_and_due(db, "gpu")["bill_due_usd"] == due_before > 0
        assert any(e["project_id"] == w.pa.id for e in after["electricity"])

    def test_nothing_new_is_reckoned_for_it(self, db, today):
        w = build(db)
        project.archive(db, CTX, w.pa)
        db.execute(DailyDevicePnl.__table__.delete().where(DailyDevicePnl.day == TODAY))
        pnl(db, w.rig, TODAY, mining="10", elec="2", kwh_m="20")
        distribution.distribute_day(db, TODAY, "allocate")
        got = {a.partner_id: a.net_usd for a in db.scalars(select(PartnerAllocation).where(
            PartnerAllocation.day == TODAY,
            PartnerAllocation.nature == DistributionNature.REALIZED))}
        assert set(got) == {w.ids["Z"]} and got[w.ids["Z"]] == 8  # the whole machine-day
        # Power now and the machines: card A is not there.
        view = home.view(db, "gpu", 7, utcnow())
        assert home._card_ident(w.a) not in {c["key"] for c in view["power"]["cards"]}  # noqa: SLF001
        # The agent still reporting it does not bring it back.
        cards.detect(db, CTX, w.rig, [cards.SeenCard(0, "RTX", "GPU-aaaa"),
                                      cards.SeenCard(1, "RTX", "GPU-bbbb")], utcnow())
        assert db.scalar(select(DeviceGpu.id).where(DeviceGpu.uuid == "GPU-aaaa",
                                                    DeviceGpu.removed_on.is_(None))) is None

    def test_restore_brings_it_back(self, db, today):
        w = build(db)
        project.archive(db, CTX, w.pa)
        with pytest.raises(project.ProjectError, match="project_archived"):
            project.archive(db, CTX, w.pa)
        project.restore(db, CTX, w.pa)
        db.refresh(w.a)
        assert w.pa.archived_at is None and w.a.removed_on is None
        page = project.overview(db, "gpu")
        assert {p["id"] for p in page["projects"]} == {w.pa.id, w.pb.id}
        assert page["capital_usd"] == 1100 and page["archived_count"] == 0
        assert rows(statement(db))[w.ids["X"]]["contributed"] == 600
        with pytest.raises(project.ProjectError, match="project_not_archived"):
            project.restore(db, CTX, w.pa)

    def test_a_card_machine_is_archived_with_it_and_restored(self, db, today):
        host = device(db, "Host")
        own = device(db, "Card machine", cards=1, host_device_id=host.id)
        (card,) = cards_of(db, own)
        p = project.save_project(db, CTX, None, "C", [{"name": "Q", "amount_usd": "50"}], [],
                                 [card.id])
        project.archive(db, CTX, p)
        assert db.get(Device, own.id).archived_at is not None
        assert db.get(Device, host.id).archived_at is None
        project.restore(db, CTX, p)
        assert db.get(Device, own.id).archived_at is None

    def test_a_one_card_salad_pc_goes_with_it_and_its_day_reaches_its_partners(self, db, today):
        """The demo, 2026-12-18: project "PC" held the one card of PC-3060, a Salad machine; after
        the archive the machine stayed, «خارج أي مشروع», and its electricity of the day went to
        nobody (unassigned electricity 0.18)."""
        pc = device(db, "PC-3060", cards=1)
        (card,) = cards_of(db, pc)
        p = project.save_project(db, CTX, None, "PC", [{"name": "Q", "amount_usd": "50"}], [],
                                 [card.id])
        acct = IntegrationAccount(platform_id=platform_id(db, "salad"), label="salad")
        db.add(acct)
        db.flush()
        link = DevicePlatformLink(device_id=pc.id, integration_account_id=acct.id,
                                  role=PlatformRole.RENTAL, external_id="PC-3060",
                                  active_from=date(2026, 12, 1))
        db.add(link)
        db.execute(PartnerAllocation.__table__.delete())
        db.execute(DailyDevicePnl.__table__.delete())
        for day in (date(2026, 12, 9), TODAY):
            pnl(db, pc, day, rental="1", elec="0.18", kwh_m="1.8")
            distribution.distribute_day(db, day, "allocate")
        project.archive(db, CTX, p)
        db.refresh(card)
        db.refresh(link)
        assert db.get(Device, pc.id).archived_at is not None
        assert link.active_to == TODAY  # no Salad estimate after the archive day
        assert card.removed_on == date(2026, 12, 11)  # its machine's day stays on the project
        # The day's row (the recompute put the real one back: none of the panel's figures) reaches
        # its partner, not nobody.
        db.execute(DailyDevicePnl.__table__.delete().where(DailyDevicePnl.day == TODAY))
        pnl(db, pc, TODAY, rental="1", elec="0.18", kwh_m="1.8")
        distribution.distribute_day(db, TODAY, "allocate")
        st = statement(db, "this_month")
        assert st["unassigned"] == dict.fromkeys(("revenue", "fees", "electricity", "expenses",
                                                  "net"), D("0.00"))
        q = db.scalars(select(Partner.id).where(Partner.name == "Q")).one()
        assert rows(st)[q]["net"] == D("1.64")
        assert salad.link_source(db, [pc.id], TODAY + timedelta(days=1))[pc.id] != "salad"
        # Restore brings the machine and the card back; the link is the owner's to make again.
        project.restore(db, CTX, p)
        db.refresh(card)
        db.refresh(link)
        assert db.get(Device, pc.id).archived_at is None and card.removed_on is None
        assert link.active_to == TODAY

    def test_the_days_before_the_archive_day_do_not_change(self, db, today):
        w = build(db)
        db.execute(DailyDevicePnl.__table__.delete().where(DailyDevicePnl.day == TODAY))
        pnl(db, w.rig, TODAY, mining="10", elec="2", kwh_m="20")  # today: re-split, as it should
        distribution.distribute_day(db, TODAY, "allocate")

        def past():
            allocations = sorted(
                (a.day, a.partner_id, a.asset_id, a.nature.value, a.revenue_usd, a.net_usd,
                 a.electricity_usd)
                for a in db.scalars(select(PartnerAllocation).where(PartnerAllocation.day < TODAY)))
            first, _last = reports.resolve_period(db, "all", None, None)
            pages = {}
            for name, period in (("november", (date(2026, 11, 1), date(2026, 11, 30))),
                                 ("until yesterday", (first, TODAY - timedelta(days=1)))):
                st = project.partners_statement(db, "gpu", *period)
                pages[name] = {"side": st["side"], "unassigned": st["unassigned"],
                               "price_diff": st["price_diff"], "rows": {
                                   pid: {k: r[k] for k in ("revenue", "electricity", "net")}
                                   for pid, r in rows(st).items()}}
            # Ended months (December runs: today is in it, and today is re-split).
            months = {pid: {m: (r["net_usd"], r["due_usd"], r["status"])
                            for m, r in by_month.items() if m < "2026-12"}
                      for pid, by_month in dues.partner_months(db, "gpu").items()}
            return {"allocations": allocations, "pages": pages, "months": months,
                    "side": project.side_figures(db, "gpu", first, TODAY - timedelta(days=1))}

        before = past()
        project.archive(db, CTX, w.pa)
        after = past()
        for part in before:
            assert after[part] == before[part], part
        project.restore(db, CTX, w.pa)
        assert past() == before


class TestDelete:
    def test_kept_marked_while_owed_then_gone_from_every_list(self, db, today):
        w = build(db)
        before = statement(db)
        assert project.delete_project(db, CTX, w.pa) == "marked"
        assert w.pa.deleted_at is not None and w.pa.archived_at is not None
        with pytest.raises(project.ProjectError, match="project_deleted"):
            project.restore(db, CTX, w.pa)
        with pytest.raises(project.ProjectError, match="project_deleted"):
            project.delete_project(db, CTX, w.pa)
        # Owed: X's December and Y's months, and the electricity. Marked wherever it shows.
        st = statement(db)
        x = rows(st)[w.ids["X"]]
        (share,) = [s for s in x["projects"] if s["id"] == w.pa.id]
        assert share["deleted_at"] is not None and share["owed"] > 0
        (power,) = [e for e in st["electricity"] if e["project_id"] == w.pa.id]
        assert power["deleted_at"] is not None and power["due_usd"] > 0
        lines = [e for m in dues.monthly(db, "gpu")["months"] for e in m["electricity"]
                 if e["project_id"] == w.pa.id]
        assert lines and all(e["deleted_at"] is not None for e in lines)
        assert [p["id"] for p in project.archived(db, "gpu")["projects"]] == [w.pa.id]
        assert w.pa.id not in [p["id"] for p in project.overview(db, "gpu")["projects"]]
        # The partner's invoice names it, marked.
        inv = invoice.build(db, "gpu", w.ids["Y"], date(2026, 12, 1), TODAY)
        (named,) = [p for p in inv["projects"] if p["id"] == w.pa.id]
        assert named["deleted"] is True
        assert invoice_pdf._named(named, {"deleted": " (محذوف)"}) == "A card (محذوف)"  # noqa: SLF001
        assert invoice_pdf.render(inv, "ar")[:4] == b"%PDF"

        # Paid in full: partners and electricity.
        for pid, owed in {s_pid: s["owed"] for s_pid, row in rows(st).items()
                          for s in row["projects"] if s["id"] == w.pa.id}.items():
            distribution.record_transaction(db, CTX, partner_id=pid, project_id=w.pa.id,
                                            kind=WithdrawalKind.ADJUSTMENT, amount_usd=owed,
                                            occurred_on=TODAY)
        project.pay_electricity(db, CTX, w.pa, TODAY)
        assert project.settled(db, w.pa)
        st = statement(db)
        assert w.pa.id not in [p["id"] for p in st["projects"]]
        assert w.pa.id not in [e["project_id"] for e in st["electricity"]]
        assert all(s["id"] != w.pa.id for r in st["partners"] for s in r["projects"])
        assert not [e for m in dues.monthly(db, "gpu")["months"] for e in m["electricity"]
                    if e["project_id"] == w.pa.id]
        assert project.archived(db, "gpu")["projects"] == []
        # Its income stays in the partners' history.
        for pid in (w.ids["X"], w.ids["Y"]):
            assert rows(st)[pid]["net"] == rows(before)[pid]["net"]
            assert rows(st)[pid]["owed"] == 0

    def test_with_nothing_on_the_books_it_is_removed(self, db, today):
        p = Project(name="Never used", kind="gpu")
        db.add(p)
        db.flush()
        assert project.delete_project(db, CTX, p) == "deleted"
        assert db.get(Project, p.id) is None


class TestRoutes:
    def test_archive_restore_delete_and_the_list(self, api, today):
        csrf = logged_in(api, "boss", Role.ADMIN)
        h = {"X-CSRF-Token": csrf}
        with api.session() as s:
            w = build(s)
            s.commit()
            pid = w.pa.id
        c = api.client
        assert c.post("/api/projects/999999/archive", headers=h).status_code == 404
        r = c.post(f"/api/projects/{pid}/archive", headers=h)
        assert r.status_code == 200, r.text
        assert (r.json()["state"], r.json()["archived_count"]) == ("archived", 1)
        again = c.post(f"/api/projects/{pid}/archive", headers=h)
        assert (again.status_code, again.json()["detail"]) == (409, "project_archived")
        listed = c.get("/api/projects?archived=1").json()
        assert listed["archived"] is True and [p["id"] for p in listed["projects"]] == [pid]
        assert listed["projects"][0]["archived_at"] and listed["projects"][0]["deleted_at"] is None
        assert all(p["archived_at"] is None for p in c.get("/api/projects").json()["projects"])
        back = c.post(f"/api/projects/{pid}/restore", headers=h)
        assert back.status_code == 200 and back.json()["state"] == "active"
        no = c.post(f"/api/projects/{pid}/restore", headers=h)
        assert (no.status_code, no.json()["detail"]) == (409, "project_not_archived")
        gone = c.delete(f"/api/projects/{pid}", headers=h)
        assert gone.status_code == 200 and gone.json()["removed"] == "marked"
        assert c.get("/api/projects?archived=1").json()["projects"][0]["deleted_at"]
        with api.session() as s:
            actions = set(s.scalars(select(AuditLog.action).where(
                AuditLog.entity_type == "project", AuditLog.entity_id == str(pid))))
        assert {"archive", "restore", "delete"} <= actions

    def test_archive_restore_and_delete_ask_for_the_action_password(self, api_conn, today):
        strict, csrf = TestActionPassword().setup_gate(api_conn)
        TestActionPassword().set_password(strict, csrf)
        with strict.session() as s:
            p = Project(name="P", kind="gpu")
            s.add(p)
            s.commit()
            pid = p.id
        h = {"X-CSRF-Token": csrf}
        for r in (strict.client.post(f"/api/projects/{pid}/archive", headers=h),
                  strict.client.post(f"/api/projects/{pid}/restore", headers=h),
                  strict.client.delete(f"/api/projects/{pid}", headers=h)):
            assert (r.status_code, r.json()["detail"]) == (428, "action_password_required")
        ok = strict.client.post(f"/api/projects/{pid}/archive", headers={
            **h, "X-Action-Password": TestActionPassword.ACTION})
        assert ok.status_code == 200, ok.text

    def test_a_viewer_cannot(self, api, today):
        csrf = logged_in(api, "watcher", Role.VIEWER)
        with api.session() as s:
            p = Project(name="P", kind="gpu")
            s.add(p)
            s.commit()
            pid = p.id
        h = {"X-CSRF-Token": csrf}
        for r in (api.client.post(f"/api/projects/{pid}/archive", headers=h),
                  api.client.post(f"/api/projects/{pid}/restore", headers=h),
                  api.client.delete(f"/api/projects/{pid}", headers=h)):
            assert r.status_code == 403
