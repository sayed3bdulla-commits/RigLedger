"""Adding a graphics machine with one code: the code is swapped once for the machine's own token.

The code works until it is used or replaced (no hour limit). One code per machine: a new one
replaces the old at once, and once used it replaces the machine's previous token. `POST
/api/agent/enroll` is reachable from the internet, so a wrong or used code give the same answer
and failed attempts are limited per client address."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, text

from app.core.timeutil import utcnow
from app.models import AuditLog, Device, EnrollAttempt, TelemetryReading
from app.models.common import DeviceType, Role, TelemetrySource
from app.services import enrolment
from app.services.audit import AuditContext
from tests.conftest import build_harness
from tests.test_auth_api import PW, login, make_user

CTX = AuditContext(request_id="test")
ACTION = "Action-Words-Long-7"
IP = "203.0.113.10"  # the test client's address (conftest)


def freeze(monkeypatch, at):
    monkeypatch.setattr(enrolment, "utcnow", lambda: at)


# ---------------------------------------------------------------- service


def test_code_works_once_then_is_invalid(db):
    dev, code = enrolment.new_machine(db, CTX, "Rig A")
    assert dev.device_type is DeviceType.GPU_RIG and dev.agent_token_hash is None
    assert len(code) >= 32 and not code.startswith("-")
    assert dev.agent_os is None and dev.miner_kind is None  # no miner chosen at enrolment
    got, token = enrolment.enroll(db, code, IP, "rig-a")
    assert got.id == dev.id and token
    assert dev.agent_token_hash == enrolment.hash_secret(token)
    assert dev.enroll_code_hash is None and dev.enrolled_at is not None
    assert dev.name == "Rig A"  # the owner's name stays
    with pytest.raises(enrolment.EnrolError) as err:
        enrolment.enroll(db, code, IP, "rig-a")
    assert str(err.value) == "invalid_code"


def test_a_code_does_not_run_out(db, monkeypatch):
    dev, code = enrolment.new_machine(db, CTX, "Rig A")
    freeze(monkeypatch, utcnow() + timedelta(days=30))
    got, _token = enrolment.enroll(db, code, IP, None)
    assert got.id == dev.id


def test_without_a_name_the_host_name_replaces_the_placeholder(db):
    first, code = enrolment.new_machine(db, CTX, None)
    second, _c = enrolment.new_machine(db, CTX, "  ")
    assert (first.name, second.name) == ("New machine", "New machine (2)")
    assert first.name_from_host and second.name_from_host
    db.add(Device(name="worker-7", device_type=DeviceType.GPU_RIG))
    db.flush()
    enrolment.enroll(db, code, IP, "worker-7")
    assert first.name == "worker-7 (2)" and not first.name_from_host  # made unique


def test_a_taken_name_gets_a_number(db):
    first, _c = enrolment.new_machine(db, CTX, "Rig A")
    second, _c = enrolment.new_machine(db, CTX, " Rig A ")
    assert (first.name, second.name) == ("Rig A", "Rig A (2)")
    assert not second.name_from_host


def test_a_new_code_replaces_the_old_and_then_the_token(db):
    dev, first = enrolment.new_machine(db, CTX, "Rig A")
    _got, old_token = enrolment.enroll(db, first, IP, "rig-a")
    second = enrolment.reissue_code(db, CTX, dev)
    third = enrolment.reissue_code(db, CTX, dev)  # made again: the second one is closed
    assert dev.agent_token_hash == enrolment.hash_secret(old_token)  # still works meanwhile
    for dead in (first, second):
        with pytest.raises(enrolment.EnrolError):
            enrolment.enroll(db, dead, IP, None)
    _got, new_token = enrolment.enroll(db, third, IP, None)
    assert dev.agent_token_hash == enrolment.hash_secret(new_token) != enrolment.hash_secret(
        old_token)


def test_an_asic_gets_no_code(db):
    asic = Device(name="Miner 1", device_type=DeviceType.ASIC)
    db.add(asic)
    db.flush()
    with pytest.raises(enrolment.NotGpu):
        enrolment.reissue_code(db, CTX, asic)


def test_failures_age_out_and_success_does_not_count(db, monkeypatch):
    now = utcnow()
    freeze(monkeypatch, now)
    for _ in range(9):
        with pytest.raises(enrolment.EnrolError):
            enrolment.enroll(db, "not-a-code", IP, None)
    _dev, code = enrolment.new_machine(db, CTX, "Rig A")
    enrolment.enroll(db, code, IP, None)  # the tenth attempt succeeds and is not a failure
    with pytest.raises(enrolment.EnrolError) as err:
        enrolment.enroll(db, "not-a-code", IP, None)  # the tenth failure
    assert str(err.value) == "invalid_code"
    with pytest.raises(enrolment.EnrolError) as err:
        enrolment.enroll(db, "not-a-code", IP, None)
    assert str(err.value) == "too_many_attempts"
    with pytest.raises(enrolment.EnrolError) as err:  # another address is not held up
        enrolment.enroll(db, "not-a-code", "198.51.100.7", None)
    assert str(err.value) == "invalid_code"
    freeze(monkeypatch, now + timedelta(minutes=15, seconds=1))
    with pytest.raises(enrolment.EnrolError) as err:
        enrolment.enroll(db, "not-a-code", IP, None)
    assert str(err.value) == "invalid_code"


def test_attempts_older_than_a_day_are_pruned(db, monkeypatch):
    now = utcnow()
    db.add(EnrollAttempt(ip=IP, at=now - timedelta(days=2), ok=False))
    db.flush()
    freeze(monkeypatch, now)
    with pytest.raises(enrolment.EnrolError):
        enrolment.enroll(db, "not-a-code", IP, None)
    ats = list(db.scalars(select(EnrollAttempt.at)))
    assert ats == [now]


def test_code_is_stored_hashed_only(db):
    dev, code = enrolment.new_machine(db, CTX, "Rig A")
    row = db.execute(text("SELECT * FROM devices WHERE id = :id"), {"id": dev.id}).mappings().one()
    assert code not in {str(v) for v in row.values()}
    assert row["enroll_code_hash"] == enrolment.hash_secret(code)
    _got, token = enrolment.enroll(db, code, IP, "rig-a")
    row = db.execute(text("SELECT * FROM devices WHERE id = :id"), {"id": dev.id}).mappings().one()
    assert token not in {str(v) for v in row.values()}
    logged = " ".join(str((a.old_values, a.new_values)) for a in db.scalars(select(AuditLog)))
    assert code not in logged and token not in logged
    assert enrolment.hash_secret(code) not in logged and enrolment.hash_secret(token) not in logged
    actions = {(a.entity_type, a.action) for a in db.scalars(select(AuditLog))}
    assert {("device", "create"), ("device_enrolment", "create"),
            ("device_enrolment", "enrol")} <= actions


def test_state_waits_for_a_reading_after_the_code(db):
    dev, code = enrolment.new_machine(db, CTX, "Rig A")
    assert enrolment.state(db, dev) == "waiting"
    enrolment.enroll(db, code, IP, None)
    assert enrolment.state(db, dev) == "waiting"
    db.add(TelemetryReading(device_id=dev.id, gpu_index=0, measured_at=dev.enrolled_at,
                            source=TelemetrySource.AGENT))
    db.flush()
    assert enrolment.state(db, dev) == "done"
    enrolment.reissue_code(db, CTX, dev)
    assert enrolment.state(db, dev) == "waiting"  # a new code: waiting for the machine again
    old = Device(name="Old rig", device_type=DeviceType.GPU_RIG)
    db.add(old)
    db.flush()
    assert enrolment.state(db, old) is None


# ---------------------------------------------------------------- routes


def gate_on(api_conn, **overrides):
    strict = build_harness(api_conn, require_action_password=True, **overrides)
    make_user(strict, role=Role.ADMIN)
    csrf = login(strict).json()["csrf_token"]
    return strict, {"X-CSRF-Token": csrf}


def set_action(client, headers):
    put = client.put("/api/control/password", headers=headers,
                     json={"account_password": PW, "new_password": ACTION})
    assert put.status_code == 200, put.text
    headers["X-Action-Password"] = ACTION


def new_code(client, headers, name="Rig A"):
    r = client.post("/api/machines/code", headers=headers, json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_code_needs_the_action_password(api_conn):
    api, headers = gate_on(api_conn, allowed_hosts=["panel.example.ts.net", "localhost"])
    client = api.client
    url = "/api/machines/code"
    none_set = client.post(url, headers=headers, json={"name": "Rig A"})
    assert (none_set.status_code, none_set.json()["detail"]) == (428, "action_password_not_set")
    set_action(client, headers)
    wrong = client.post(url, headers={**headers, "X-Action-Password": "not-it"},
                        json={"name": "Rig A"})
    assert (wrong.status_code, wrong.json()["detail"]) == (400, "wrong_password")
    with api.session() as s:
        assert s.scalar(select(Device.id)) is None  # nothing was made
    got = new_code(client, headers)
    code = got["code"]
    assert set(got) == {"device_id", "name", "code", "commands"}
    assert got["name"] == "Rig A"
    assert got["commands"] == {
        "linux": f"curl -fsSL https://panel.example.ts.net/agent/install.sh | sudo bash -s -- "
                 f"{code}",
        "windows": 'powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((irm '
                   f'https://panel.example.ts.net/agent/install.ps1))) -Code {code}"',
    }


def test_the_name_is_optional(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    r = api.client.post("/api/machines/code", headers=headers, json={})
    assert r.status_code == 200 and r.json()["name"] == "New machine"
    r = api.client.post("/api/machines/code", headers=headers, json={"name": None})
    assert r.json()["name"] == "New machine (2)"


def test_a_viewer_cant_make_a_code(api_conn):
    api = build_harness(api_conn)
    make_user(api, username="viewer", role=Role.VIEWER)
    csrf = login(api, "viewer").json()["csrf_token"]
    r = api.client.post("/api/machines/code", headers={"X-CSRF-Token": csrf}, json={})
    assert r.status_code == 403


def test_without_a_host_the_commands_say_where_to_put_it(api_conn):
    api, headers = gate_on(api_conn, allowed_hosts=[])
    set_action(api.client, headers)
    got = new_code(api.client, headers)
    assert got["commands"]["linux"].startswith("curl -fsSL https://<panel-host>/agent/install.sh")


def enroll(client, code, hostname="rig-a"):
    return client.post("/api/agent/enroll", json={"code": code, "hostname": hostname})


def test_enrol_route_gives_the_token_once(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    code = new_code(api.client, headers)["code"]
    bare = build_harness(api_conn).client  # the machine has no session
    r = enroll(bare, code)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"token", "device", "os", "miner", "miner_start"}
    assert (body["device"], body["os"], body["miner"], body["miner_start"]) == (
        "Rig A", None, None, None)
    assert enroll(bare, code).json() == {"detail": "invalid_code"}


def test_wrong_and_used_give_the_same_error(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    used = new_code(api.client, headers)["code"]
    bare = build_harness(api_conn).client
    assert enroll(bare, used).status_code == 200
    answers = [enroll(bare, used), enroll(bare, "x" * 32)]
    assert {(a.status_code, a.content) for a in answers} == {(400, b'{"detail":"invalid_code"}')}


def test_eleventh_failure_in_15_min_is_429(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    code = new_code(api.client, headers)["code"]
    bare = build_harness(api_conn).client
    for i in range(10):
        r = enroll(bare, f"wrong-code-{i:02d}-" + "x" * 30)
        assert r.status_code == 400, (i, r.text)
    # Even the right code waits now, so guessing can't go on.
    held = enroll(bare, code)
    assert (held.status_code, held.json()) == (429, {"detail": "too_many_attempts"})
    with api.session() as s:
        dev = s.scalars(select(Device).where(Device.name == "Rig A")).one()
        assert dev.agent_token_hash is None and dev.enroll_code_hash is not None


def test_the_agent_sends_its_cards_and_the_reply_is_unchanged(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    code = new_code(api.client, headers, name=None)["code"]
    bare = build_harness(api_conn).client
    reply = enroll(bare, code, hostname="gpu-box")
    assert reply.json()["device"] == "gpu-box"
    token = reply.json()["token"]
    r = bare.post("/api/telemetry", json={"gpus": [{"index": 0, "temp_c": "55",
                                                     "name": "NVIDIA GeForce RTX 3060"}]},
                  headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 202, r.text
    assert set(r.json()) == {"accepted", "device", "mining", "restart", "miner"}
    assert r.json()["miner"] == {"kind": None}
    # A graphics machine is then named after the card it holds, as everywhere else.
    [machine] = api.client.get("/api/monitoring").json()["devices"]
    assert machine["enrolment"] == "done" and machine["name"] == "RTX 3060 1x"
    assert machine["cards"]  # the card the agent found is on the machine


def test_enrolment_shows_waiting_until_the_first_reading(api_conn):
    api, headers = gate_on(api_conn)
    client = api.client
    set_action(client, headers)
    code = new_code(client, headers)["code"]
    new_code(client, headers, name="Rig B")  # never used

    def states():
        devices = {d["name"]: d["enrolment"] for d in client.get("/api/devices").json()}
        monitor = {d["name"]: d["enrolment"]
                   for d in client.get("/api/monitoring").json()["devices"]}
        assert devices == monitor
        return devices

    with api.session() as s:
        s.add(Device(name="Old rig", device_type=DeviceType.GPU_RIG))
        s.commit()
    assert states() == {"Rig A": "waiting", "Rig B": "waiting", "Old rig": None}
    bare = build_harness(api_conn).client
    token = enroll(bare, code).json()["token"]
    assert states()["Rig A"] == "waiting"  # enrolled, no reading yet
    bare.post("/api/telemetry", json={"gpus": []}, headers={"Authorization": f"Bearer {token}"})
    assert states()["Rig A"] == "waiting"  # an empty upload is no reading
    bare.post("/api/telemetry", json={"gpus": [{"index": 0}]},
              headers={"Authorization": f"Bearer {token}"})
    assert states()["Rig A"] == "done"
    assert states()["Rig B"] == "waiting"  # its code still works


@pytest.mark.parametrize("how", ["checked", "raced"])
def test_a_name_taken_meanwhile_is_409_name_taken(api_conn, monkeypatch, how):
    """Two owners adding the same name at once: the name is free when looked at, then taken by
    the time the machine is made (seen by create_device's check, or by the unique index)."""
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    with api.session() as s:
        s.add(Device(name="Rig A", device_type=DeviceType.GPU_RIG))
        s.commit()
    monkeypatch.setattr(enrolment, "free_name", lambda _db, wanted, keep=None: wanted)
    if how == "raced":
        def made_meanwhile(db, _ctx, **fields):
            device = Device(name=fields["name"], device_type=fields["device_type"])
            db.add(device)
            db.flush()
            return device

        monkeypatch.setattr(enrolment.device_service, "create_device", made_meanwhile)
    r = api.client.post("/api/machines/code", headers=headers, json={"name": "Rig A"})
    assert (r.status_code, r.json()["detail"]) == (409, "name_taken")
    with api.session() as s:
        assert s.scalar(select(func.count()).select_from(Device)
                        .where(Device.name == "Rig A")) == 1


def test_the_old_routes_are_gone(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    made = new_code(api.client, headers)
    assert api.client.post("/api/devices/enroll-code", headers=headers,
                           json={"name": "x"}).status_code in (404, 405)
    assert api.client.post(f"/api/devices/{made['device_id']}/enroll-code", headers=headers,
                           json={}).status_code in (404, 405)


# ---------------------------------------------------------------- a new code, same machine


def renew(client, headers, device_id):
    return client.post(f"/api/machines/{device_id}/code", headers=headers)


def test_a_new_code_for_an_enrolled_machine(api_conn):
    api, headers = gate_on(api_conn, allowed_hosts=["panel.example.ts.net"])
    set_action(api.client, headers)
    first = new_code(api.client, headers)
    bare = build_harness(api_conn).client
    old_token = enroll(bare, first["code"]).json()["token"]
    got = renew(api.client, headers, first["device_id"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert set(body) == {"device_id", "name", "code", "commands"}
    assert body["device_id"] == first["device_id"] and body["code"] != first["code"]
    assert body["commands"]["linux"].endswith(f"| sudo bash -s -- {body['code']}")

    def send(token):
        return bare.post("/api/telemetry", json={"gpus": [{"index": 0}]},
                         headers={"Authorization": f"Bearer {token}"}).status_code

    assert send(old_token) == 202  # the old token works until the new code is used
    new_token = enroll(bare, body["code"]).json()["token"]
    assert send(old_token) == 401 and send(new_token) == 202


def test_a_new_code_closes_the_unused_one(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    first = new_code(api.client, headers)
    second = renew(api.client, headers, first["device_id"]).json()
    bare = build_harness(api_conn).client
    assert enroll(bare, first["code"]).status_code == 400
    assert enroll(bare, second["code"]).status_code == 200


def test_a_new_code_needs_a_gpu_machine_and_the_password(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    with api.session() as s:
        asic = Device(name="Miner 1", device_type=DeviceType.ASIC)
        s.add(asic)
        s.commit()
        asic_id = asic.id
    r = renew(api.client, headers, asic_id)
    assert (r.status_code, r.json()["detail"]) == (409, "not_gpu")
    assert renew(api.client, headers, 99999).status_code == 404
    made_id = new_code(api.client, headers)["device_id"]
    wrong = renew(api.client, {**headers, "X-Action-Password": "not-it"}, made_id)
    assert (wrong.status_code, wrong.json()["detail"]) == (400, "wrong_password")


def test_device_list_says_whether_an_agent_token_exists(api_conn):
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    made = new_code(api.client, headers)

    def flag():
        rows = api.client.get("/api/devices").json()
        return next(r for r in rows if r["id"] == made["device_id"])["agent_configured"]

    assert flag() is False
    assert enroll(build_harness(api_conn).client, made["code"]).status_code == 200
    assert flag() is True


def test_rotating_the_agent_token_ends_a_live_code(api_conn):
    """A machine given its token by hand needs no code any more: a code still live would be a
    second way to take over the machine's identity."""
    api, headers = gate_on(api_conn)
    set_action(api.client, headers)
    made = new_code(api.client, headers)
    r = api.client.post(f"/api/devices/{made['device_id']}/agent-token", headers=headers,
                        json={"password": ACTION})
    assert r.status_code == 200, r.text
    with api.session() as s:
        dev = s.get(Device, made["device_id"])
        assert dev.agent_token_hash == enrolment.hash_secret(r.json()["token"])
        assert dev.enroll_code_hash is None
    assert enroll(build_harness(api_conn).client, made["code"]).status_code == 400
