"""Adding an ASIC = connecting it: a name (optional) and its local IP; the panel reads the rest.

The probe never reaches a real machine here: `asic.probe` (or the integration's readers) is
replaced in every test. Addresses are from documentation/private ranges only."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select

from app.integrations import machines as api
from app.integrations.base import IntegrationError
from app.models import Device, DevicePlatformLink, IntegrationAccount
from app.models.common import DeviceType, PlatformRole
from app.services import asic, machines
from app.services.audit import AuditContext
from tests.test_enrolment import gate_on, set_action
from tests.test_integrations import CGMINER_POOLS, CGMINER_STATS, CGMINER_SUMMARY

pytestmark = pytest.mark.integration

CTX = AuditContext(request_id="test")
NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def reading():
    return api.parse_cgminer(CGMINER_SUMMARY, CGMINER_STATS, CGMINER_POOLS)


def answers(monkeypatch, *, kind="cgminer", model="Antminer X1", with_reading=True):
    seen = []

    def fake(ip, transport=None):
        seen.append(ip)
        if kind is None:
            return asic.Probe(False, None, None, None)
        r = reading() if with_reading else None
        if r is not None:
            r.model = model
        return asic.Probe(True, kind, model, r)

    monkeypatch.setattr(asic, "probe", fake)
    return seen


# ---------------------------------------------------------------- the IP rules


@pytest.mark.parametrize("ip", ["10.0.0.5", "172.16.4.2", "172.31.255.1", "192.168.1.20",
                                "100.64.0.7", " 192.168.1.21 "])
def test_private_and_tailscale_addresses_are_accepted(ip):
    assert machines.lan_ip(ip) == ip.strip()


@pytest.mark.parametrize("ip", ["8.8.8.8", "172.32.0.1", "192.168.1.300", "192.168.01.2",
                                "fd00::1", "miner.local", "", "127.0.0.1", "100.128.0.1"])
def test_other_addresses_are_refused(ip):
    assert machines.lan_ip(ip) is None


# ---------------------------------------------------------------- the service


def test_a_machine_that_answers_is_named_after_its_model_and_read_at_once(db, monkeypatch):
    seen = answers(monkeypatch)
    device, found = asic.add(db, CTX, None, "192.168.1.20")
    assert seen == ["192.168.1.20"]
    assert (found.reachable, found.kind, found.model) == (True, "cgminer", "Antminer X1")
    assert device.name == "Antminer X1" and device.device_type is DeviceType.ASIC
    assert str(device.internal_ip) == "192.168.1.20" and device.lan_kind == "cgminer"
    [row] = [m for m in machines.summary(db) if m["device_id"] == device.id]
    assert row["ip"] == "192.168.1.20" and row["ok"] is True
    assert row["power_w"] == D(1174)  # the reading taken when it was added
    link = db.scalars(select(DevicePlatformLink).where(
        DevicePlatformLink.device_id == device.id)).one()
    assert link.role is PlatformRole.MINING


def test_a_machine_that_doesnt_answer_is_saved_anyway(db, monkeypatch):
    answers(monkeypatch, kind=None)
    device, found = asic.add(db, CTX, None, "192.168.1.20")
    assert (found.reachable, found.kind, found.model) == (False, None, None)
    assert device.name == "ASIC 192.168.1.20" and device.lan_kind is None


def test_the_given_name_wins_and_names_are_made_unique(db, monkeypatch):
    answers(monkeypatch)
    first, _ = asic.add(db, CTX, "Miner 1", "192.168.1.20")
    second, _ = asic.add(db, CTX, "Miner 1", "192.168.1.21")
    assert (first.name, second.name) == ("Miner 1", "Miner 1 (2)")


def test_an_ip_in_use_is_refused_but_an_archived_ones_is_free(db, monkeypatch):
    answers(monkeypatch)
    first, _ = asic.add(db, CTX, "Miner 1", "192.168.1.20")
    with pytest.raises(asic.IpInUse):
        asic.add(db, CTX, "Miner 2", "192.168.1.20")
    from app.models.common import DeviceStatus

    first.status, first.archived_at = DeviceStatus.ARCHIVED, NOW
    db.flush()
    again, _ = asic.add(db, CTX, "Miner 2", "192.168.1.20")
    assert again.id != first.id


def test_a_bad_ip_makes_nothing(db, monkeypatch):
    seen = answers(monkeypatch)
    with pytest.raises(asic.BadIp):
        asic.add(db, CTX, "Miner 1", "8.8.8.8")
    assert seen == [] and db.scalar(select(Device.id)) is None


def test_a_wrong_ip_is_put_right(db, monkeypatch):
    answers(monkeypatch, kind=None)
    device, _ = asic.add(db, CTX, "Miner 1", "192.168.1.20")
    answers(monkeypatch, kind="iceriver", model=None, with_reading=False)
    found = asic.change_ip(db, CTX, device, "192.168.1.30")
    assert found.reachable and found.kind == "iceriver"
    assert str(device.internal_ip) == "192.168.1.30" and device.lan_kind == "iceriver"
    account = machines.lan_account(db, device, NOW)
    assert account.config["ip"] == "192.168.1.30" and account.config["kind"] == "iceriver"
    other, _ = asic.add(db, CTX, "Miner 2", "192.168.1.31")
    with pytest.raises(asic.IpInUse):
        asic.change_ip(db, CTX, other, "192.168.1.30")
    asic.change_ip(db, CTX, device, "192.168.1.30")  # its own IP again is fine
    rig = Device(name="Rig", device_type=DeviceType.GPU_RIG)
    db.add(rig)
    db.flush()
    with pytest.raises(asic.NotAsic):
        asic.change_ip(db, CTX, rig, "192.168.1.40")


# ---------------------------------------------------------------- the probe itself


def test_the_probe_asks_cgminer_first_then_iceriver(monkeypatch):
    asked = []

    def ask(ip, command, timeout=api.TIMEOUT):
        asked.append((command, timeout))
        return {"summary": CGMINER_SUMMARY, "stats": CGMINER_STATS,
                "pools": CGMINER_POOLS}[command]

    monkeypatch.setattr(api, "_ask_cgminer", ask)
    kind, got = api.probe("192.168.1.20", httpx.Client())
    assert kind == "cgminer" and got.model == "Antminer X1 (GMiner 1.30)"
    assert asked[0] == ("summary", api.PROBE_TIMEOUT)

    def silent(ip, command, timeout=api.TIMEOUT):
        raise IntegrationError("network", "timeout")

    monkeypatch.setattr(api, "_ask_cgminer", silent)
    from tests.test_integrations import ICERIVER_REPLY

    http = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=ICERIVER_REPLY)))
    kind, got = api.probe("192.168.1.21", http)
    assert kind == "iceriver" and got.hashrate_hs == D("368580000")
    down = httpx.Client(transport=httpx.MockTransport(
        lambda request: (_ for _ in ()).throw(httpx.ConnectError("down"))))
    assert api.probe("192.168.1.22", down) is None


# ---------------------------------------------------------------- the minute reader


def test_the_reader_reads_the_machines_in_the_database(db, monkeypatch):
    answers(monkeypatch, kind=None)
    device, _ = asic.add(db, CTX, "Miner 1", "192.168.1.20")
    asked = []

    def probe(ip, http, timeout=api.PROBE_TIMEOUT):
        asked.append(ip)
        return "cgminer", reading()

    monkeypatch.setattr(api, "probe", probe)
    outcome = machines.read_all(db, None, NOW)
    assert outcome == {"Miner 1": "ok"} and asked == ["192.168.1.20"]
    assert device.lan_kind == "cgminer"  # the kind that answered is kept

    def cgminer(ip, timeout=api.TIMEOUT):
        asked.append(("read", ip))
        return reading()

    monkeypatch.setattr(api, "read_cgminer", cgminer)
    machines.read_all(db, None, NOW + timedelta(minutes=1))
    assert asked[-1] == ("read", "192.168.1.20")


def test_machines_list_lines_are_added_once_by_name_or_ip(db, monkeypatch, tmp_path):
    monkeypatch.setattr(api, "read_cgminer", lambda ip, timeout=api.TIMEOUT: reading())
    answers(monkeypatch)
    already, _ = asic.add(db, CTX, "Miner 1", "192.168.1.20")
    listed = tmp_path / "machines.list"
    listed.write_text(
        "# name|kind|ip|wallet|coin|watts|usd a day\n"
        "Miner 1|cgminer|192.168.1.99||||\n"       # there by name
        "Other name|cgminer|192.168.1.20||||\n"    # there by IP
        "Miner 2|cgminer|192.168.1.21|||480|2.4\n"
        "Broken line\n"
        "Public|cgminer|8.8.8.8||||\n",
        encoding="utf-8")
    rows = machines.parse_list(listed)
    machines.read_all(db, rows, NOW)
    machines.read_all(db, rows, NOW + timedelta(minutes=1))
    names = sorted(db.scalars(select(Device.name).where(Device.device_type == DeviceType.ASIC)))
    assert names == ["Miner 1", "Miner 2"]
    assert str(already.internal_ip) == "192.168.1.20"
    added = db.scalars(select(Device).where(Device.name == "Miner 2")).one()
    assert str(added.internal_ip) == "192.168.1.21" and added.lan_kind == "cgminer"
    from app.services import settings as cfg_service

    rate = cfg_service.device_rate_on(db, added.id, NOW.date())
    assert rate.power_w_mining == 480 and rate.mining_estimate_usd_per_hour == D("0.1")
    assert machines.parse_list(tmp_path / "missing.list") == []


def test_an_old_machine_from_the_list_takes_its_ip_by_name(db, monkeypatch):
    """A machine the old reader made (no IP on it yet) is not made again: it takes the IP."""
    monkeypatch.setattr(api, "read_cgminer", lambda ip, timeout=api.TIMEOUT: reading())
    old = Device(name="Miner 1", device_type=DeviceType.ASIC)
    db.add(old)
    db.flush()
    machines.read_all(db, [{"name": "Miner 1", "kind": "cgminer", "ip": "192.168.1.20",
                            "address": "", "coin": "", "watts": "", "usd_per_day": ""}], NOW)
    assert str(old.internal_ip) == "192.168.1.20" and old.lan_kind == "cgminer"
    assert db.scalars(select(IntegrationAccount).join(
        DevicePlatformLink, DevicePlatformLink.integration_account_id == IntegrationAccount.id
    ).where(DevicePlatformLink.device_id == old.id)).one().config["ip"] == "192.168.1.20"


# ---------------------------------------------------------------- routes


def test_add_route_rules_and_reply(api_conn, monkeypatch):
    answers(monkeypatch)
    harness, headers = gate_on(api_conn)
    client = harness.client
    no_password = client.post("/api/machines/asic", headers=headers,
                              json={"ip": "192.168.1.20"})
    assert no_password.status_code == 428
    set_action(client, headers)
    r = client.post("/api/machines/asic", headers=headers, json={"ip": "192.168.1.20"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"device_id", "name", "reachable", "kind", "model"}
    assert (body["name"], body["reachable"], body["kind"], body["model"]) == (
        "Antminer X1", True, "cgminer", "Antminer X1")
    again = client.post("/api/machines/asic", headers=headers,
                        json={"name": "Miner 2", "ip": "192.168.1.20"})
    assert (again.status_code, again.json()["detail"]) == (409, "ip_in_use")
    bad = client.post("/api/machines/asic", headers=headers, json={"ip": "8.8.8.8"})
    assert (bad.status_code, bad.json()["detail"]) == (422, "bad_ip")
    with harness.session() as s:
        assert s.scalar(select(Device.id).where(Device.name == "Miner 2")) is None


def test_change_ip_route(api_conn, monkeypatch):
    answers(monkeypatch)
    harness, headers = gate_on(api_conn)
    client = harness.client
    set_action(client, headers)
    first = client.post("/api/machines/asic", headers=headers,
                        json={"name": "Miner 1", "ip": "192.168.1.20"}).json()
    client.post("/api/machines/asic", headers=headers, json={"name": "Miner 2",
                                                             "ip": "192.168.1.21"})
    url = f"/api/machines/{first['device_id']}/ip"
    r = client.put(url, headers=headers, json={"ip": "192.168.1.30"})
    assert r.status_code == 200 and r.json()["name"] == "Miner 1"
    taken = client.put(url, headers=headers, json={"ip": "192.168.1.21"})
    assert (taken.status_code, taken.json()["detail"]) == (409, "ip_in_use")
    bad = client.put(url, headers=headers, json={"ip": "1.2.3.4"})
    assert (bad.status_code, bad.json()["detail"]) == (422, "bad_ip")
    assert client.put("/api/machines/99999/ip", headers=headers,
                      json={"ip": "192.168.1.40"}).status_code == 404
    with harness.session() as s:
        assert str(s.get(Device, first["device_id"]).internal_ip) == "192.168.1.30"
