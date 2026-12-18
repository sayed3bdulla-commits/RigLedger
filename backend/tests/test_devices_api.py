
"""Phase 5a HTTP API: devices, cards, rates, maintenance, catalog, tariffs, expenses,
FX rates and versioned settings (GPU.md §4, §6, §13, §14; §18 test #2)."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.models import AuditLog, DailyDevicePnl
from app.models.common import Role
from tests.test_auth_api import logged_in

pytestmark = pytest.mark.integration


def h(csrf):
    return {"X-CSRF-Token": csrf}


def rtx_4090_id(api) -> int:
    models = api.client.get("/api/gpu-models").json()
    return next(m["id"] for m in models if m["model_name"] == "RTX 4090")


def new_device(api, csrf, name="Rig-A", **extra):
    body = {
        "name": name,
        "device_type": "gpu_rig",
        "other_components_cost_usd": "800",
        "assembly_cost_usd": "50",
        "shipping_customs_cost_usd": "25.5",
        "cards": [{"gpu_model_id": rtx_4090_id(api), "slot": 0, "purchase_price_usd": "1599.99"}],
        **extra,
    }
    r = api.client.post("/api/devices", json=body, headers=h(csrf))
    assert r.status_code == 201, r.text
    return r.json()


class TestDevices:
    def test_create_edit_archive_restore(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf, internal_ip="192.168.1.50")
        assert D(dev["total_cost_usd"]) == D("2475.49")
        assert dev["internal_ip"] == "192.168.1.50" and len(dev["cards"]) == 1

        r = api.client.patch(
            f"/api/devices/{dev['id']}", json={"assembly_cost_usd": "60"}, headers=h(csrf)
        )
        assert r.status_code == 200 and D(r.json()["total_cost_usd"]) == D("2485.49")

        assert (
            api.client.post(
                f"/api/devices/{dev['id']}/archive", json={"reason": "sold"}, headers=h(csrf)
            ).json()["status"]
            == "archived"
        )
        assert api.client.get("/api/devices").json() == []  # hidden by default
        assert len(api.client.get("/api/devices?include_archived=true").json()) == 1
        r = api.client.patch(f"/api/devices/{dev['id']}", json={"notes": "x"}, headers=h(csrf))
        assert r.status_code == 409  # archived devices are read-only
        r = api.client.post(f"/api/devices/{dev['id']}/restore", headers=h(csrf))
        assert r.json()["status"] == "active" and r.json()["archived_at"] is None

        with api.session() as s:
            actions = [
                a.action
                for a in s.scalars(
                    select(AuditLog).where(AuditLog.entity_type == "device").order_by(AuditLog.id)
                )
            ]
        assert actions == ["create", "update", "archive", "restore"]

    @pytest.mark.parametrize(
        "bad",
        [
            {"other_components_cost_usd": "-1"},
            {"internal_ip": "not-an-ip"},
            {"device_type": "toaster"},
            {"cards": [{"purchase_price_usd": "-5"}]},
        ],
    )
    def test_invalid_input_rejected(self, api, bad):
        csrf = logged_in(api, "ed", Role.EDITOR)
        body = {"name": "Bad", "device_type": "gpu_rig", **bad}
        assert api.client.post("/api/devices", json=body, headers=h(csrf)).status_code == 422

    def test_duplicate_name(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        new_device(api, csrf)
        r = api.client.post(
            "/api/devices", json={"name": "Rig-A", "device_type": "gpu_rig"}, headers=h(csrf)
        )
        assert r.status_code == 409

    def test_cards_add_and_remove(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        r = api.client.post(
            f"/api/devices/{dev['id']}/cards",
            json={
                "slot": 1,
                "purchase_price_usd": "400",
                "serial_number": "SN1",
                "installed_on": "2026-02-01",
            },
            headers=h(csrf),
        )
        assert r.status_code == 201
        card = r.json()
        dup = api.client.post(
            f"/api/devices/{dev['id']}/cards", json={"serial_number": "SN1"}, headers=h(csrf)
        )
        assert dup.status_code == 422
        early = api.client.post(
            f"/api/devices/{dev['id']}/cards/{card['id']}/remove",
            json={"removed_on": "2026-01-01"},
            headers=h(csrf),
        )
        assert early.status_code == 422
        ok = api.client.post(
            f"/api/devices/{dev['id']}/cards/{card['id']}/remove",
            json={"removed_on": "2026-03-01"},
            headers=h(csrf),
        )
        assert ok.status_code == 200
        # removed cards no longer count toward the device cost
        assert D(api.client.get(f"/api/devices/{dev['id']}").json()["total_cost_usd"]) == D(
            "2475.49"
        )

    def test_viewer_cannot_change_devices(self, api):
        csrf = logged_in(api, "v", Role.VIEWER)
        r = api.client.post(
            "/api/devices", json={"name": "X", "device_type": "asic"}, headers=h(csrf)
        )
        assert r.status_code == 403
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
        current = api.client.get(f"/api/devices/{dev['id']}").json()["current_rate"]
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
    def test_catalog_has_builtin_models_and_accepts_custom(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        names = {m["model_name"] for m in api.client.get("/api/gpu-models").json()}
        assert {"RTX 3060", "RTX 5090"} <= names
        r = api.client.post(
            "/api/gpu-models",
            json={
                "manufacturer": "AMD",
                "model_name": "RX 7900 XTX",
                "vram_gb": 24,
                "memory_type": "GDDR6",
                "reference_power_w": 355,
            },
            headers=h(csrf),
        )
        assert r.status_code == 201 and r.json()["is_builtin"] is False

    def test_reference_hashrate_requires_source_and_matching_unit(self, api):
        csrf = logged_in(api, "ed", Role.EDITOR)
        good = {
            "gpu_model_id": rtx_4090_id(api),
            "algorithm": "kawpow",
            "coin": "RVN",
            "hashrate": "60",
            "unit": "MH/s",
            "source": "Own benchmark, stock clocks",
            "source_date": "2026-10-01",
        }
        assert (
            api.client.post("/api/reference-hashrates", json=good, headers=h(csrf)).status_code
            == 201
        )
        assert (
            api.client.post(
                "/api/reference-hashrates", json={**good, "source": ""}, headers=h(csrf)
            ).status_code
            == 422
        )
        assert (
            api.client.post(
                "/api/reference-hashrates", json={**good, "unit": "Sol/s"}, headers=h(csrf)
            ).status_code
            == 422
        )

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
        csrf = logged_in(api, "ed", Role.EDITOR)
        dev = new_device(api, csrf)
        url = f"/api/devices/{dev['id']}/maintenance"
        r = api.client.post(
            url,
            json={
                "occurred_at": "2026-10-02T08:00:00Z",
                "kind": "cleaning",
                "description": "Dust filters",
                "downtime_hours": "1.5",
            },
            headers=h(csrf),
        )
        assert r.status_code == 201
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
        assert {"CLORE", "BHD"} <= bases

    def test_settings_versioned_and_validated(self, api):
        csrf = logged_in(api)
        assert api.client.get("/api/settings").json()["timezone"] == "Asia/Bahrain"
        r = api.client.put(
            "/api/settings/display_currency",
            json={"value": "BHD", "reason": "local"},
            headers=h(csrf),
        )
        assert r.status_code == 200
        assert api.client.get("/api/settings").json()["display_currency"] == "BHD"
        history = [
            v
            for v in api.client.get("/api/settings/history").json()
            if v["key"] == "display_currency"
        ]
        assert [v["value"] for v in history] == ["BHD", "USD"]  # old value kept
        for key, value in (
            ("timezone", "Mars/Base"),
            ("accounting_day_start_hour", 24),
            ("loss_policy", "ignore"),
            ("secret_key", "x"),
            ("display_currency", "BHD"),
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
