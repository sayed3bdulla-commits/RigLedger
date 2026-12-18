"""The Salad API (salad.md): who may read and change, the action password, refusals as short codes,
and the shapes the pages read."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.core.security import Role
from app.core.timeutil import utcnow
from app.models import Device, DeviceGpu, GpuModel, SaladDemandSample, SaladEntry, User
from app.models.common import DeviceType
from app.services import accounting
from tests.test_auth_api import PW, login, make_user

pytestmark = pytest.mark.integration


class Client:
    def __init__(self, api, username="owner", role=Role.ADMIN):
        make_user(api, username, role)
        response = login(api, username)
        assert response.status_code == 200, response.text
        self.http, self.csrf = api.client, response.json()["csrf_token"]

    def get(self, url, **kw):
        return self.http.get(url, **kw)

    def delete(self, url, **headers):
        return self.http.delete(url, headers={"X-CSRF-Token": self.csrf, **headers})

    def post(self, url, body, **headers):
        return self.http.post(url, json=body, headers={"X-CSRF-Token": self.csrf, **headers})


def setup_rig(api, name="Salad API rig"):
    with api.session() as s:
        rig = Device(name=name, device_type=DeviceType.GPU_RIG)
        s.add(rig)
        s.flush()
        model = s.scalar(select(GpuModel.id).where(GpuModel.model_name == "RTX 3090"))
        s.add(DeviceGpu(device_id=rig.id, gpu_model_id=model, slot=0))
        s.add(SaladDemandSample(taken_at=utcnow() - timedelta(minutes=5),
                                name="NVIDIA GeForce RTX 3090", display_name="NVIDIA RTX 3090",
                                tier="high", utilization_pct=D(130),
                                avg_rate=D("0.10445574537194141"), top25_rate=D("0.127"),
                                min_rate=D("0.072"), max_rate=D("0.16"), variant_names=[]))
        s.commit()
        return rig.id, model


def today(api):
    with api.session() as s:
        return accounting.business_today(s)


def test_a_viewer_reads_but_cannot_change(api):
    rig, _model = setup_rig(api)
    viewer = Client(api, "watcher", Role.VIEWER)
    got = viewer.get("/api/salad")
    assert got.status_code == 200
    assert set(got.json()) == {"machines", "entries", "last_entry_at", "estimate_since_last_usd",
                               "demand"}
    assert viewer.get("/api/salad/demand/models").status_code == 200
    assert viewer.get("/api/salad/demand", params={"gpu": "NVIDIA GeForce RTX 3090",
                                                   "range": "24h"}).status_code == 200
    day = today(api).isoformat()
    for url, body in (("/api/salad/machines", {"device_id": rig, "from_day": day}),
                      ("/api/salad/entries", {"lifetime_usd": "1"}),
                      (f"/api/salad/machines/{rig}/end", {"to_day": day}),
                      ("/api/salad/entries/1/void", {"reason": "x"})):
        assert viewer.post(url, body).status_code == 403, url
    assert viewer.delete(f"/api/salad/machines/{rig}").status_code == 403
    partner_manager = Client(api, "pm", Role.PARTNER_MANAGER)
    assert partner_manager.post("/api/salad/entries", {"lifetime_usd": "1"}).status_code == 403


def test_machines_entries_and_void_through_the_api(api):
    rig, model = setup_rig(api)
    editor = Client(api, "editor", Role.EDITOR)
    start = (today(api) - timedelta(days=2)).isoformat()
    made = editor.post("/api/salad/machines", {"device_id": rig, "from_day": start,
                                               "salad_machine_id": "chef-7f3a"})
    assert made.status_code == 201, made.text
    assert made.json() == {"device_id": rig, "since": start, "until": None}
    again = editor.post("/api/salad/machines", {"device_id": rig, "from_day": start})
    assert (again.status_code, again.json()["detail"]) == (409, "already_salad_machine")

    first = editor.post("/api/salad/entries", {"lifetime_usd": "12.5",
                                               "at": (utcnow() - timedelta(hours=30)).isoformat()})
    assert first.status_code == 201, first.text
    assert (first.json()["earned_usd"], first.json()["scope_device_id"]) == ("0", None)
    second = editor.post("/api/salad/entries", {"lifetime_usd": "14.75"})
    assert second.status_code == 201, second.text
    body = second.json()
    assert (body["lifetime_usd"], body["earned_usd"], body["created_by"]) == (
        "14.75000000", "2.25000000", "Editor")
    assert body["from"] is not None and body["voided_at"] is None

    got = editor.get("/api/salad").json()
    (machine,) = got["machines"]
    with api.session() as s:
        s.scalars(select(User).where(User.username == "editor")).one().display_name = ""
        s.commit()
    assert {e["created_by"] for e in editor.get("/api/salad").json()["entries"]} == {
        None}  # never the login name
    assert machine == {"device_id": rig, "name": "Salad API rig", "model": "RTX 3090",
                       "since": start, "until": None, "salad_machine_id": "chef-7f3a",
                       "state": "stopped", "rate_per_hour": "0.104455745371941410",
                       "rate_source": "salad_avg"}
    assert [e["earned_usd"] for e in got["entries"]] == ["2.25000000", "0"]
    assert got["demand"]["count"] == 1 and got["estimate_since_last_usd"] == "0"

    models = editor.get("/api/salad/demand/models").json()
    assert models[0]["our_model_ids"] == [model] and models[0]["demand_pct"] == "100"
    history = editor.get("/api/salad/demand", params={"gpu": "NVIDIA GeForce RTX 3090"}).json()
    assert history["now"]["tier"] == "high" and len(history["points"]) == 1
    assert history["potential"]["per_day_avg"] == "2.50693789"
    missing = editor.get("/api/salad/demand", params={"gpu": "NVIDIA GeForce RTX 9999"})
    assert (missing.status_code, missing.json()["detail"]) == (404, "gpu_not_found")
    assert editor.get("/api/salad/demand", params={"gpu": "x", "range": "2y"}).status_code == 422

    entry_id = body["id"]
    no_reason = editor.post(f"/api/salad/entries/{entry_id}/void", {"reason": ""})
    assert no_reason.status_code == 422
    voided = editor.post(f"/api/salad/entries/{entry_id}/void", {"reason": "typo"})
    assert voided.status_code == 200, voided.text
    assert voided.json()["voided_at"] is not None and voided.json()["earned_usd"] is None
    twice = editor.post(f"/api/salad/entries/{entry_id}/void", {"reason": "typo"})
    assert (twice.status_code, twice.json()["detail"]) == (409, "already_voided")
    assert editor.post("/api/salad/entries/999999/void", {"reason": "x"}).status_code == 404

    ended = editor.post(f"/api/salad/machines/{rig}/end", {"to_day": today(api).isoformat()})
    assert ended.status_code == 200, ended.text
    assert ended.json()["until"] == today(api).isoformat()


@pytest.mark.parametrize(("body", "code"), [
    ({"lifetime_usd": "-0.01"}, "lifetime_negative"),
    ({"lifetime_usd": "1000000000000"}, "lifetime_too_large"),
    ({"lifetime_usd": "1.123456789"}, "lifetime_too_many_decimals"),
    ({"lifetime_usd": "1", "at": "2999-01-01T00:00:00+00:00"}, "at_in_future"),
    ({"lifetime_usd": "1", "at": "2026-12-01T10:00:00"}, "at_needs_timezone"),
])
def test_entry_refusals_come_back_as_codes(api, body, code):
    editor = Client(api, "editor", Role.EDITOR)
    got = editor.post("/api/salad/entries", body)
    assert (got.status_code, got.json()["detail"]) == (422, code)


def test_refusals_that_need_the_books(api):
    rig, _model = setup_rig(api)
    other, _ = setup_rig(api, "Not on Salad")
    editor = Client(api, "editor", Role.EDITOR)
    not_salad = editor.post("/api/salad/entries", {"lifetime_usd": "1", "device_id": other})
    assert (not_salad.status_code, not_salad.json()["detail"]) == (422, "not_a_salad_machine")
    unknown = editor.post("/api/salad/entries", {"lifetime_usd": "1", "device_id": 999999})
    assert unknown.status_code == 404
    assert editor.post("/api/salad/machines", {
        "device_id": rig, "from_day": (today(api) - timedelta(days=1)).isoformat()}
    ).status_code == 201
    assert editor.post("/api/salad/entries", {
        "lifetime_usd": "5", "at": (utcnow() - timedelta(hours=2)).isoformat()}).status_code == 201
    lower = editor.post("/api/salad/entries", {"lifetime_usd": "4.99"})
    assert (lower.status_code, lower.json()["detail"]) == (422, "lower_than_previous")
    with api.session() as s:  # nothing of a refused entry is kept
        assert len(s.scalars(select(SaladEntry)).all()) == 1
    future = editor.post(f"/api/salad/machines/{other}/end", {"to_day": today(api).isoformat()})
    assert (future.status_code, future.json()["detail"]) == (404, "not_a_salad_machine")


def test_unmarking_a_machine(api):
    rig, _model = setup_rig(api)
    editor = Client(api, "editor", Role.EDITOR)
    start = today(api).isoformat()
    for url in (f"/api/salad/machines/{rig}",):
        assert editor.delete(url).json()["detail"] == "not_a_salad_machine"
    assert editor.post("/api/salad/machines", {"device_id": rig, "from_day": start}
                       ).status_code == 201
    entry = editor.post("/api/salad/entries", {"lifetime_usd": "1", "device_id": rig}).json()
    kept = editor.delete(f"/api/salad/machines/{rig}")
    assert (kept.status_code, kept.json()["detail"]) == (409, "machine_has_entries")
    assert editor.post(f"/api/salad/entries/{entry['id']}/void", {"reason": "x"}).status_code == 200
    before = editor.post(f"/api/salad/machines/{rig}/end", {
        "to_day": (today(api) - timedelta(days=1)).isoformat()})
    assert (before.status_code, before.json()["detail"]) == (422, "to_day_before_from_day")
    gone = editor.delete(f"/api/salad/machines/{rig}")
    assert (gone.status_code, gone.json()) == (200, {"device_id": rig, "removed": True})
    assert editor.get("/api/salad").json()["machines"] == []


def test_changes_ask_for_the_action_password(api_conn):
    from tests.conftest import build_harness

    strict = build_harness(api_conn, require_action_password=True)
    owner = Client(strict)
    assert owner.post("/api/salad/entries", {"lifetime_usd": "1"}).json()["detail"] == (
        "action_password_not_set")
    password = "Salad-Action-Words-9"  # noqa: S105 - a test's own password
    assert strict.client.put("/api/control/password",
                             json={"account_password": PW, "new_password": password},
                             headers={"X-CSRF-Token": owner.csrf}).status_code == 200
    asked = owner.post("/api/salad/entries", {"lifetime_usd": "1"})
    assert (asked.status_code, asked.json()["detail"]) == (428, "action_password_required")
    wrong = owner.post("/api/salad/entries", {"lifetime_usd": "1"},
                       **{"X-Action-Password": "not-it-at-all"})
    assert wrong.status_code == 400
    done = owner.post("/api/salad/entries", {"lifetime_usd": "1"},
                      **{"X-Action-Password": password})
    assert done.status_code == 201, done.text
    assert owner.delete("/api/salad/machines/1").json()["detail"] == "action_password_required"
    assert owner.get("/api/salad").status_code == 200  # reading asks nothing


def test_the_salad_account_stays_off_the_accounts_page(api):
    rig, _model = setup_rig(api)
    owner = Client(api)
    made = owner.post("/api/salad/machines", {"device_id": rig, "from_day": today(api).isoformat()})
    assert made.status_code == 201
    assert all(a["platform"] != "salad" for a in owner.get("/api/integrations").json())
    monitoring = owner.get("/api/monitoring")
    assert monitoring.status_code == 200, monitoring.text
    (found,) = [d for d in monitoring.json()["devices"] if d["id"] == rig]
    assert found["rental_linked"] is False  # a Salad link is not a Clore server
