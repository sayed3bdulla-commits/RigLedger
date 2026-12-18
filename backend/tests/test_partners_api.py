"""HTTP flow for partners & accounting: permissions, validation, end-to-end distribution."""

from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import AuditLog, Device, Platform, RevenueRecord
from app.models.common import DeviceType, RevenueNature, RevenueSource, RevenueStream, Role
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration


def h(csrf):
    return {"X-CSRF-Token": csrf}


def seed_device_with_revenue(api, gross="10.00") -> int:
    with api.session() as s:
        dev = Device(name="Rig-API", device_type=DeviceType.GPU_RIG)
        s.add(dev)
        s.flush()
        pid = s.scalar(select(Platform.id).where(Platform.code == "manual"))
        s.add(RevenueRecord(platform_id=pid, source_record_id="api-1", device_id=dev.id,
                            stream=RevenueStream.MINING, nature=RevenueNature.ACTUAL,
                            source=RevenueSource.PLATFORM_REPORTED,
                            period_start=datetime(2026, 9, 30, 21, tzinfo=UTC),
                            period_end=datetime(2026, 10, 1, 21, tzinfo=UTC),
                            currency="USD", gross_amount=D(gross), fee_amount=D(0),
                            net_amount=D(gross)))
        s.commit()
        return dev.id


def test_routes_are_published_in_openapi(api):
    paths = api.client.get("/api/openapi.json").json()["paths"]
    for p in ("/api/partners", "/api/assets", "/api/contributions", "/api/partners/balances",
              "/api/assets/{asset_id}/ownership", "/api/partner-transactions",
              "/api/accounting/recompute", "/api/accounting/daily", "/api/devices"):
        assert p in paths


class TestPermissions:
    def test_viewer_reads_but_cannot_change(self, api):
        csrf = logged_in(api, "viewer1", Role.VIEWER)
        assert api.client.get("/api/partners").status_code == 200
        assert api.client.get("/api/partners/balances").status_code == 200
        r = api.client.post("/api/partners", json={"code": "P1", "name": "A"}, headers=h(csrf))
        assert r.status_code == 403

    def test_editor_cannot_manage_partners(self, api):
        csrf = logged_in(api, "editor1", Role.EDITOR)
        r = api.client.post("/api/partners", json={"code": "P1", "name": "A"}, headers=h(csrf))
        assert r.status_code == 403

    def test_partner_manager_can(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        r = api.client.post("/api/partners", json={"code": "p1", "name": "A"}, headers=h(csrf))
        assert r.status_code == 201 and r.json()["code"] == "P1"

    def test_anonymous_rejected(self, api):
        assert api.client.get("/api/partners").status_code == 401


class TestFlow:
    def test_contributions_to_balances_end_to_end(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        c = api.client
        device_id = seed_device_with_revenue(api, "10.00")
        ids = [c.post("/api/partners", json={"code": f"P{i}", "name": f"Partner {i}"},
                      headers=h(csrf)).json()["id"] for i in (1, 2, 3)]
        asset = c.post("/api/assets", json={"kind": "device", "name": "Rig-API",
                                            "ownership_method": "contribution",
                                            "device_id": device_id}, headers=h(csrf)).json()
        for pid, amount in zip(ids, ("600", "900", "1000"), strict=True):
            r = c.post("/api/contributions", json={"partner_id": pid, "asset_id": asset["id"],
                                                   "amount_usd": amount,
                                                   "contributed_on": "2026-01-05"},
                       headers=h(csrf))
            assert r.status_code == 201
        preview = c.get(f"/api/assets/{asset['id']}/contribution-shares?as_of=2026-01-05").json()
        assert {k: D(v) for k, v in preview["percentages"].items()} == {
            str(ids[0]): 24, str(ids[1]): 36, str(ids[2]): 40}
        r = c.post(f"/api/assets/{asset['id']}/ownership",
                   json={"effective_from": "2026-01-05", "method": "contribution"},
                   headers=h(csrf))
        assert r.status_code == 201
        assets = c.get("/api/assets").json()
        assert {D(s["percent"]) for s in assets[0]["current_shares"]} == {24, 36, 40}

        r = c.post("/api/accounting/recompute", json={"from": "2026-10-01", "to": "2026-10-01"},
                   headers=h(csrf))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["days"] == 1 and body["device_days"] == 1 and body["unallocated"] == []

        daily = c.get("/api/accounting/daily?from=2026-10-01&to=2026-10-01").json()
        assert D(daily[0]["net_profit_actual"]) == 10
        balances = {b["partner_id"]: b for b in
                    c.get("/api/partners/balances?as_of=2026-10-31").json()}
        assert [D(balances[i]["net_realized_usd"]) for i in ids] == [D("2.4"), D("3.6"), 4]
        assert isinstance(balances[ids[0]]["balance_usd"], str)  # money is sent as a string
        raw = c.get("/api/partners/balances?as_of=2026-10-31").text
        assert "E-" not in raw and '"fees_usd":"0.00000000"' in raw  # plain notation

        tx = c.post("/api/partner-transactions",
                    json={"partner_id": ids[2], "kind": "withdrawal", "amount_usd": "1.50",
                          "occurred_on": "2026-10-15"}, headers=h(csrf)).json()
        after = c.get("/api/partners/balances?as_of=2026-10-31").json()
        assert D(after[2]["balance_usd"]) == D("2.5")
        r = c.post(f"/api/partner-transactions/{tx['id']}/void", json={"reason": "typo"},
                   headers=h(csrf))
        assert r.status_code == 200 and r.json()["void_reason"] == "typo"
        assert c.post(f"/api/partner-transactions/{tx['id']}/void", json={"reason": "again"},
                      headers=h(csrf)).status_code == 409
        with api.session() as s:
            actions = {(a.action, a.entity_type) for a in s.scalars(select(AuditLog))}
        assert {("create", "contribution"), ("set_ownership", "asset"),
                ("recompute", "accounting"), ("void", "partner_transaction")} <= actions


class TestValidation:
    def test_fixed_shares_must_total_100(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        c = api.client
        p = c.post("/api/partners", json={"code": "P1", "name": "A"}, headers=h(csrf)).json()
        pool = c.post("/api/assets", json={"kind": "shared_pool", "name": "Pool",
                                           "ownership_method": "fixed_percent"},
                      headers=h(csrf)).json()
        r = c.post(f"/api/assets/{pool['id']}/ownership",
                   json={"effective_from": "2026-01-01", "method": "fixed_percent",
                         "shares": {str(p["id"]): "90"}}, headers=h(csrf))
        assert r.status_code == 422 and "100" in r.json()["detail"]

    def test_negative_contribution_rejected(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        c = api.client
        p = c.post("/api/partners", json={"code": "P1", "name": "A"}, headers=h(csrf)).json()
        pool = c.post("/api/assets", json={"kind": "shared_pool", "name": "Pool",
                                           "ownership_method": "contribution"},
                      headers=h(csrf)).json()
        r = c.post("/api/contributions", json={"partner_id": p["id"], "asset_id": pool["id"],
                                               "amount_usd": "-5", "contributed_on": "2026-01-01"},
                   headers=h(csrf))
        assert r.status_code == 422

    def test_device_asset_needs_real_device(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        r = api.client.post("/api/assets", json={"kind": "device", "name": "x",
                                                 "ownership_method": "fixed_percent",
                                                 "device_id": 999999}, headers=h(csrf))
        assert r.status_code == 409

    def test_recompute_range_limits(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        for body in ({"from": "2026-10-02", "to": "2026-10-01"},
                     {"from": "2025-01-01", "to": "2026-10-01"}):
            assert api.client.post("/api/accounting/recompute", json=body,
                                   headers=h(csrf)).status_code == 422

    def test_duplicate_partner_code(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        api.client.post("/api/partners", json={"code": "P1", "name": "A"}, headers=h(csrf))
        r = api.client.post("/api/partners", json={"code": "p1", "name": "B"}, headers=h(csrf))
        assert r.status_code == 409
