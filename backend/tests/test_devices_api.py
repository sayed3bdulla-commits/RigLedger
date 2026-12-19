
"""HTTP API: devices (list, restore), rates, maintenance log, catalog, tariffs, expenses, FX rates
and versioned settings."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import DailyDevicePnl
from app.models.common import DeviceType, Role
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration


def h(csrf):
    return {"X-CSRF-Token": csrf}


def rtx_4090_id(api) -> int:
    from sqlalchemy import select

    from app.models import GpuModel

    with api.session() as s:
        return s.scalars(select(GpuModel.id).where(GpuModel.model_name == "RTX 4090")).first()


def new_device(api, csrf, name="Rig-A", **extra):
    """A machine as the service makes one (machines come from an install code or an IP now)."""
    from app.services import devices as device_service
    from app.services.audit import AuditContext

    with api.session() as s:
        dev = device_service.create_device(
            s, AuditContext(request_id="test"), name=name, device_type=DeviceType.GPU_RIG,
            other_components_cost_usd="800", assembly_cost_usd="50",
            shipping_customs_cost_usd="25.5",
            cards=[{"gpu_model_id": rtx_4090_id(api), "slot": 0, "purchase_price_usd": "1599.99"}],
            **extra)
        s.commit()
        dev_id = dev.id
    return device_of(api, dev_id)


def device_of(api, dev_id):
    rows = api.client.get("/api/devices?include_archived=true").json()
    return next(d for d in rows if d["id"] == dev_id)


class TestDevices:
    def test_list_and_restore(self, api):
        from app.models import Device
        from app.services import devices as device_service
        from app.services.audit import AuditContext

        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf, internal_ip="192.168.1.50")
        assert D(dev["total_cost_usd"]) == D("2475.49")
        assert dev["internal_ip"] == "192.168.1.50" and len(dev["cards"]) == 1
        with api.session() as s:
            device_service.archive_device(s, AuditContext(), s.get(Device, dev["id"]), "sold")
            s.commit()
        assert api.client.get("/api/devices").json() == []  # hidden by default
        assert len(api.client.get("/api/devices?include_archived=true").json()) == 1
        r = api.client.post(f"/api/devices/{dev['id']}/restore", headers=h(csrf))
        assert r.json()["status"] == "active" and r.json()["archived_at"] is None

    def test_viewer_cannot_restore(self, api):
        csrf = logged_in(api, "v", Role.VIEWER)
        assert api.client.post("/api/devices/1/restore", headers=h(csrf)).status_code == 403
        assert api.client.get("/api/devices").status_code == 200


class TestRates:
    def test_rate_versions_and_current_rate(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        url = f"/api/devices/{dev['id']}/rates"
        base = {
            "rental_price": "87.6",
            "rental_price_currency": "USD",
            "rental_price_period": "day",
            "rental_fee_percent": "5",
            "mining_coin": "RVN",
            "mining_algorithm": "kawpow",
            "target_hashrate": "60",
            "target_hashrate_unit": "MH/s",
            "power_w_mining": 450,
            "power_w_rental": 400,
        }
        assert (
            api.client.post(
                url, json={"effective_from": "2026-01-01", **base}, headers=h(csrf)
            ).status_code
            == 201
        )
        assert (
            api.client.post(
                url,
                json={"effective_from": "2026-06-01", **base, "rental_price": "96"},
                headers=h(csrf),
            ).status_code
            == 201
        )
        history = api.client.get(url).json()
        assert [r["effective_from"] for r in history] == ["2026-06-01", "2026-01-01"]
        current = device_of(api, dev["id"])["current_rate"]
        assert D(current["rental_price"]) == 96 and current["rental_price_period"] == "day"
        dup = api.client.post(url, json={"effective_from": "2026-06-01"}, headers=h(csrf))
        assert dup.status_code == 422

    @pytest.mark.parametrize(
        ("bad", "reason"),
        [
            ({"rental_price": "3.65"}, "period"),  # price without currency/period
            (
                {
                    "target_hashrate": "130",
                    "target_hashrate_unit": "TH/s",
                    "mining_algorithm": "equihash144_5",
                },
                "does not fit",
            ),
            ({"target_hashrate": "130", "target_hashrate_unit": "XH/s"}, "unknown"),
            ({"target_hashrate": "130"}, "together"),
        ],
    )
    def test_rate_validation(self, api, bad, reason):
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        r = api.client.post(
            f"/api/devices/{dev['id']}/rates",
            json={"effective_from": "2026-01-01", **bad},
            headers=h(csrf),
        )
        assert r.status_code == 422 and reason in r.text

    def test_fee_over_100_rejected_by_schema(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        r = api.client.post(
            f"/api/devices/{dev['id']}/rates",
            json={"effective_from": "2026-01-01", "rental_fee_percent": "120"},
            headers=h(csrf),
        )
        assert r.status_code == 422


class TestCatalogAndOperations:
    def test_tariff_versions(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        body = {"effective_from": "2026-01-01", "usd_per_kwh": "0.10"}
        assert api.client.post("/api/tariffs", json=body, headers=h(csrf)).status_code == 201
        assert api.client.post("/api/tariffs", json=body, headers=h(csrf)).status_code == 409
        assert (
            api.client.post(
                "/api/tariffs",
                json={**body, "effective_from": "2026-02-01", "usd_per_kwh": "-1"},
                headers=h(csrf),
            ).status_code
            == 422
        )
        # A price entered wrong is put right where it stands (the owner, 2026-12-13).
        [row] = api.client.get("/api/tariffs").json()
        fixed = api.client.put(f"/api/tariffs/{row['id']}", json={"usd_per_kwh": "0.0425"},
                               headers=h(csrf))
        assert fixed.status_code == 200 and fixed.json()["usd_per_kwh"].startswith("0.0425")
        assert fixed.json()["effective_from"] == "2026-01-01"
        assert api.client.put("/api/tariffs/999999", json={"usd_per_kwh": "0.1"},
                              headers=h(csrf)).status_code == 404

    def test_expense_rules_void_and_effect_on_accounting(self, api):
        csrf = logged_in(api, "admin", Role.ADMIN)
        dev = new_device(api, csrf)
        base = {
            "incurred_on": "2026-10-01",
            "category": "cooling",
            "description": "Fan",
            "amount_usd": "12.50",
        }
        missing = api.client.post(
            "/api/expenses", json={**base, "allocation": "device_only"}, headers=h(csrf)
        )
        assert missing.status_code == 422
        r = api.client.post(
            "/api/expenses",
            json={**base, "allocation": "device_only", "device_id": dev["id"]},
            headers=h(csrf),
        )
        assert r.status_code == 201
        api.client.post(
            "/api/accounting/recompute",
            json={"from": "2026-10-01", "to": "2026-10-01"},
            headers=h(csrf),
        )
        with api.session() as s:
            row = s.scalars(
                select(DailyDevicePnl).where(
                    DailyDevicePnl.device_id == dev["id"], DailyDevicePnl.day == date(2026, 10, 1)
                )
            ).one()
            assert row.other_expenses == D("12.5") and row.net_profit_actual == D("-12.5")
        exp_id = r.json()["id"]
        assert (
            api.client.post(
                f"/api/expenses/{exp_id}/void", json={"reason": "duplicate"}, headers=h(csrf)
            ).json()["void_reason"]
            == "duplicate"
        )
        api.client.post(
            "/api/accounting/recompute",
            json={"from": "2026-10-01", "to": "2026-10-01"},
            headers=h(csrf),
        )
        with api.session() as s:
            row = s.scalars(
                select(DailyDevicePnl).where(
                    DailyDevicePnl.device_id == dev["id"], DailyDevicePnl.day == date(2026, 10, 1)
                )
            ).one()
            assert row.other_expenses == 0

    def test_maintenance_log(self, api):
        from datetime import UTC, datetime

        from app.models import MaintenanceLog
        from app.models.common import MaintenanceKind

        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        with api.session() as s:
            s.add(MaintenanceLog(device_id=dev["id"], kind=MaintenanceKind.CLEANING,
                                 occurred_at=datetime(2026, 10, 2, 8, tzinfo=UTC),
                                 description="Dust filters"))
            s.commit()
        url = f"/api/devices/{dev['id']}/maintenance"
        assert api.client.get(url).json()[0]["description"] == "Dust filters"


class TestFxAndSettings:
    def test_fx_is_admin_only(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        r = api.client.post(
            "/api/fx-rates",
            json={"base": "CLORE", "rate": "0.02", "as_of": "2026-10-01T00:00:00Z"},
            headers=h(csrf),
        )
        assert r.status_code == 403

    def test_admin_adds_fx_rate(self, api):
        csrf = logged_in(api)
        r = api.client.post(
            "/api/fx-rates",
            json={"base": "clore", "rate": "0.0215", "as_of": "2026-10-01T00:00:00Z"},
            headers=h(csrf),
        )
        assert (
            r.status_code == 201 and r.json()["base"] == "CLORE" and r.json()["source"] == "manual"
        )
        bases = {x["base"] for x in api.client.get("/api/fx-rates").json()}
        assert {"CLORE", "LOCAL"} <= bases  # the local currency's rate (round 6)

    def test_settings_versioned_and_validated(self, api):
        csrf = logged_in(api)
        assert api.client.get("/api/settings").json()["timezone"] == "Asia/Bahrain"
        r = api.client.put(
            "/api/settings/display_currency",
            json={"value": "BHD", "reason": "local"},
            headers=h(csrf),
        )
        assert r.status_code == 200
        # "BHD" from an older client is the local currency, stored and answered as LOCAL.
        assert api.client.get("/api/settings").json()["display_currency"] == "LOCAL"
        history = [
            v
            for v in api.client.get("/api/settings/history").json()
            if v["key"] == "display_currency"
        ]
        assert [v["value"] for v in history] == ["LOCAL", "USD"]  # old value kept
        for key, value in (
            ("timezone", "Mars/Base"),
            ("accounting_day_start_hour", 24),
            ("loss_policy", "ignore"),
            ("secret_key", "x"),
            ("display_currency", "EUR"),
        ):
            assert (
                api.client.put(
                    f"/api/settings/{key}", json={"value": value}, headers=h(csrf)
                ).status_code
                == 422
            ), key

    def test_settings_change_is_admin_only(self, api):
        csrf = logged_in(api, "pm", Role.PARTNER_MANAGER)
        r = api.client.put(
            "/api/settings/loss_policy", json={"value": "carry_forward"}, headers=h(csrf)
        )
        assert r.status_code == 403
