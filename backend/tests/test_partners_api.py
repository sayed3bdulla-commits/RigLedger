"""HTTP flow for partners & accounting: permissions, validation, end-to-end distribution. Partners,
assets and their shares are made by the projects (`services.project`); the partner routes read
them and take the dues and electricity payments."""

from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import Device, Platform, RevenueRecord
from app.models.common import (
    AssetKind,
    DeviceType,
    OwnershipMethod,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    Role,
)
from app.services import ownership
from app.services.audit import AuditContext
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration
CTX = AuditContext(request_id="test")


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
    for p in ("/api/partners", "/api/assets", "/api/partners/statement", "/api/dues",
              "/api/accounting/recompute", "/api/devices"):
        assert p in paths
    # Round 7: routes nothing called any more are gone.
    for p in ("/api/contributions", "/api/partners/balances", "/api/partner-transactions",
              "/api/assets/{asset_id}/ownership", "/api/dues/banner", "/api/partners/uptime",
              "/api/gpu-models", "/api/reference-hashrates", "/api/market",
              "/api/wallets/sale-preview", "/api/devices/{device_id}/mining-estimate"):
        assert p not in paths


class TestPermissions:
    FEES = {"kind": "gpu", "from_month": "2026-12", "default": {"mode": "none"}, "partners": {}}

    def test_viewer_reads_but_cannot_change(self, api):
        csrf = logged_in(api, "viewer1", Role.VIEWER)
        assert api.client.get("/api/partners").status_code == 200
        assert api.client.get("/api/dues?kind=gpu").status_code == 200
        r = api.client.post("/api/dues/fees", json=self.FEES, headers=h(csrf))
        assert r.status_code == 403

    def test_editor_cannot_manage_partners(self, api):
        csrf = logged_in(api, "editor1", Role.EDITOR)
        r = api.client.post("/api/dues/fees", json=self.FEES, headers=h(csrf))
        assert r.status_code == 403

    def test_partner_manager_can(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        r = api.client.post("/api/dues/fees", json=self.FEES, headers=h(csrf))
        assert r.status_code == 200, r.text

    def test_anonymous_rejected(self, api):
        assert api.client.get("/api/partners").status_code == 401


class TestFlow:
    def test_contributions_to_the_partners_share_of_the_day(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        c = api.client
        device_id = seed_device_with_revenue(api, "10.00")
        with api.session() as s:
            ids = [ownership.create_partner(s, CTX, code=f"P{i}", name=f"Partner {i}").id
                   for i in (1, 2, 3)]
            asset = ownership.create_asset(s, CTX, kind=AssetKind.DEVICE, name="Rig-API",
                                           ownership_method=OwnershipMethod.CONTRIBUTION,
                                           device_id=device_id)
            for pid, amount in zip(ids, ("600", "900", "1000"), strict=True):
                ownership.add_contribution(s, CTX, partner_id=pid, asset_id=asset.id,
                                           amount_usd=D(amount), contributed_on=date(2026, 1, 5))
            ownership.set_ownership(s, CTX, asset_id=asset.id, effective_from=date(2026, 1, 5),
                                    method=OwnershipMethod.CONTRIBUTION)
            s.commit()
        assets = c.get("/api/assets").json()
        assert {D(s["percent"]) for s in assets[0]["current_shares"]} == {24, 36, 40}

        r = c.post("/api/accounting/recompute", json={"from": "2026-10-01", "to": "2026-10-01"},
                   headers=h(csrf))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["days"] == 1 and body["device_days"] == 1 and body["unallocated"] == []
        daily = c.get("/api/reports/day/2026-10-01").json()["devices"]
        assert D(daily[0]["net_profit_actual"]) == 10


class TestValidation:
    def test_recompute_range_limits(self, api):
        csrf = logged_in(api, "pm1", Role.PARTNER_MANAGER)
        for body in ({"from": "2026-10-02", "to": "2026-10-01"},
                     {"from": "2025-01-01", "to": "2026-10-01"}):
            assert api.client.post("/api/accounting/recompute", json=body,
                                   headers=h(csrf)).status_code == 422
