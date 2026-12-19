"""Round 7 security and accuracy fixes: the action password and own-password checks are limited and
audited, password hashing is bounded, a name's lockout can't keep the owner out, user management is
the owner's, a manual sync waits its turn, the request id is the server's, and more."""

import ipaddress
import socket
import threading
from datetime import timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select, text, update

from app.core import security
from app.core.config import Settings
from app.core.timeutil import utcnow
from app.integrations import machines as machines_api
from app.integrations.base import IntegrationError
from app.models import AuditLog, DailyDevicePnl, LoginAttempt, RevenueRecord, User, UserSession
from app.models.common import MiningRecognition, RevenueNature, RevenueSource, RevenueStream, Role
from app.services import accounting, audit, distribution
from app.services import machines as machines_svc
from tests.conftest import build_harness
from tests.test_auth_api import PW, login, make_user

pytestmark = pytest.mark.integration

ACTION = "Action-Words-Long-7"


def owner_with_gate(api_conn):
    strict = build_harness(api_conn, require_action_password=True)
    make_user(strict, "owner")
    csrf = login(strict, "owner").json()["csrf_token"]
    r = strict.client.put("/api/control/password", headers={"X-CSRF-Token": csrf},
                          json={"account_password": PW, "new_password": ACTION})
    assert r.status_code == 200, r.text
    return strict, csrf


def signed_in(api_conn, username, role=Role.ADMIN, **settings):
    h = build_harness(api_conn, **{"require_action_password": True, **settings})
    make_user(h, username, role)
    r = login(h, username)
    assert r.status_code == 200, r.text
    return h, r.json()["csrf_token"]


def audit_actions(h):
    with h.session() as s:
        return list(s.scalars(select(AuditLog.action).order_by(AuditLog.id)))


# ---------------------------------------------------------------- SEC-01


def test_an_account_without_the_permission_gets_no_answer_about_the_action_password(api_conn):
    owner_with_gate(api_conn)
    viewer, csrf = signed_in(api_conn, "viewer1", Role.VIEWER)
    body = {"username": "x", "display_name": "x", "password": "Zz-123456789-abc", "role": "admin"}
    for guess in ("guess-one-xxxxx", ACTION):
        r = viewer.client.post("/api/users", json=body,
                               headers={"X-CSRF-Token": csrf, "X-Action-Password": guess})
        assert (r.status_code, r.json()["detail"]) == (403, "forbidden")
    # A partner holding the password but not the owner's role: the same, for owner-only routes.
    partner, their = signed_in(api_conn, "partner")
    for guess in ("guess-one-xxxxx", ACTION):
        r = partner.client.post("/api/users", json=body,
                                headers={"X-CSRF-Token": their, "X-Action-Password": guess})
        assert r.status_code == 403


def test_wrong_action_passwords_are_limited_and_audited(api_conn):
    owner, owner_csrf = owner_with_gate(api_conn)
    partner, csrf = signed_in(api_conn, "partner")

    def write(password):
        return partner.client.post("/api/integrations/remove", json={"ids": []},
                                   headers={"X-CSRF-Token": csrf, "X-Action-Password": password})

    for i in range(5):
        r = write(f"wrong-guess-{i}-xxxx")
        assert (r.status_code, r.json()["detail"]) == (400, "wrong_password"), i
    held = write(ACTION)  # even the right one waits now
    assert (held.status_code, held.json()["detail"]) == (429, "too_many_attempts")
    assert 0 < int(held.headers["retry-after"]) <= 15 * 60
    assert audit_actions(partner).count("action_password_failed") == 5
    # The owner, from the same address, isn't held by the partner's failures.
    mine = owner.client.post("/api/integrations/remove", json={"ids": []},
                             headers={"X-CSRF-Token": owner_csrf, "X-Action-Password": ACTION})
    assert mine.status_code != 429


def test_wrong_current_passwords_are_limited_and_audited(api_conn):
    h, csrf = signed_in(api_conn, "editor1", Role.EDITOR)
    bad = {"current_password": "not-the-password", "new_password": "Another-Pass-77"}
    for _ in range(5):
        r = h.client.post("/api/auth/change-password", json=bad, headers={"X-CSRF-Token": csrf})
        assert r.json()["detail"] == "wrong_current_password"
    good = {**bad, "current_password": PW}
    r = h.client.post("/api/auth/change-password", json=good, headers={"X-CSRF-Token": csrf})
    assert (r.status_code, r.json()["detail"]) == (429, "too_many_attempts")
    assert audit_actions(h).count("own_password_failed") == 5


def test_a_sign_in_cant_write_under_a_password_checks_key(api_conn):
    h = build_harness(api_conn)
    owner = make_user(h, "owner")
    for _ in range(6):
        login(h, f"\x01action:{owner}", "whatever-xxxxx")
    with h.session() as s:
        names = s.scalars(select(LoginAttempt.username)).all()
    assert names and not any(n.startswith("\x01") for n in names)


# ---------------------------------------------------------------- SEC-02


def test_password_hashing_is_bounded_and_a_full_queue_is_503(api_conn, monkeypatch):
    h = build_harness(api_conn)
    make_user(h, "owner")
    full = threading.BoundedSemaphore(1)
    full.acquire()
    monkeypatch.setattr(security, "_hash_slots", full)
    monkeypatch.setattr(security, "HASH_WAIT_SECONDS", 0.01)
    r = login(h, "owner")
    assert (r.status_code, r.json()) == (503, {"detail": "busy"})
    assert r.headers["retry-after"] == "5"
    assert security.MAX_CONCURRENT_HASHES <= 4  # 64 MiB each, under the API's 512 MB


# ---------------------------------------------------------------- SEC-03


def test_a_names_lockout_doesnt_stop_an_address_with_no_failures(api_conn):
    h = build_harness(api_conn)
    make_user(h, "owner")
    with h.session() as s:  # someone elsewhere typed five wrong passwords for "owner"
        for _ in range(5):
            s.add(LoginAttempt(username="owner", ip_address="198.51.100.7", success=False,
                               attempted_at=utcnow()))
        s.commit()
    assert login(h, "owner").status_code == 200
    # The address that failed is still held for that name.
    h.client.cookies.clear()
    with h.session() as s:
        s.execute(update(LoginAttempt).values(ip_address="203.0.113.10"))
        s.commit()
    assert login(h, "owner").status_code == 429


# ---------------------------------------------------------------- SEC-04


def test_user_management_is_the_owners_alone(api_conn):
    strict, owner_csrf = owner_with_gate(api_conn)
    victim = make_user(strict, "partner_b")
    partner, csrf = signed_in(api_conn, "partner_a")
    headers = {"X-CSRF-Token": csrf, "X-Action-Password": ACTION}
    taken = partner.client.post(f"/api/users/{victim}/password", headers=headers,
                                json={"new_password": "Taken-Over-9876"})
    assert taken.status_code == 403
    made = partner.client.post("/api/users", headers=headers, json={
        "username": "extra", "display_name": "x", "password": "Zz-123456789-abc", "role": "admin"})
    assert made.status_code == 403
    off = partner.client.patch(f"/api/users/{victim}", headers=headers, json={"is_active": False})
    assert off.status_code == 403
    assert partner.client.get("/api/users").status_code == 200  # the list stays visible
    owner_headers = {"X-CSRF-Token": owner_csrf, "X-Action-Password": ACTION}
    r = strict.client.post(f"/api/users/{victim}/password", headers=owner_headers,
                           json={"new_password": "Reset-By-Owner-77"})
    assert r.status_code == 204


# ---------------------------------------------------------------- SEC-05


def test_a_manual_sync_waits_for_a_running_pass_and_keeps_a_gap(api_conn, migrated_engine,
                                                                 monkeypatch):
    from app.services import sync

    ran = []
    monkeypatch.setattr(sync, "run_pass", lambda *_a, **_k: ran.append(1) or {
        "at": "now", "accounts": [], "prices": {}, "alerts": 0})
    h, csrf = signed_in(api_conn, "owner")
    other = migrated_engine.connect()
    try:
        assert other.scalar(text("select pg_try_advisory_lock(:k)"), {"k": sync.ADVISORY_LOCK})
        busy = h.client.post("/api/sync/run", headers={"X-CSRF-Token": csrf})
        assert (busy.status_code, busy.json()["detail"]) == (409, "sync_running")
        other.execute(text("select pg_advisory_unlock(:k)"), {"k": sync.ADVISORY_LOCK})
    finally:
        other.close()
    assert h.client.post("/api/sync/run", headers={"X-CSRF-Token": csrf}).status_code == 200
    again = h.client.post("/api/sync/run", headers={"X-CSRF-Token": csrf})
    assert (again.status_code, again.json()["detail"]) == (429, "sync_too_soon")
    assert 0 < int(again.headers["retry-after"]) <= 60
    assert ran == [1]


# ---------------------------------------------------------------- SEC-07


def test_the_request_id_is_the_servers(api_conn):
    h = build_harness(api_conn)
    make_user(h, "owner")
    r = login(h, "owner", **{"X-Request-ID": "forged-request-0001"})
    assert r.headers["x-request-id"] != "forged-request-0001"
    assert len(r.headers["x-request-id"]) == 32
    assert r.headers["x-client-request-id"] == "forged-request-0001"
    with h.session() as s:
        ids = s.scalars(select(AuditLog.request_id).where(AuditLog.action == "login")).all()
    assert ids == [r.headers["x-request-id"]]


# ---------------------------------------------------------------- SEC-08 / SEC-09


@pytest.mark.parametrize("ip", ["172.17.0.1", "172.17.255.254", "100.100.100.100"])
def test_the_host_and_its_services_are_not_miners(ip):
    assert machines_svc.lan_ip(ip) is None


def test_this_computers_own_address_is_not_a_miner(monkeypatch):
    monkeypatch.setattr(machines_svc, "own_addresses",
                        lambda: frozenset({ipaddress.IPv4Address("192.168.1.50")}))
    assert machines_svc.lan_ip("192.168.1.50") is None
    assert machines_svc.lan_ip("192.168.1.51") == "192.168.1.51"


def _serve(send):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def run():
        conn, _ = server.accept()
        try:
            conn.recv(1024)
            send(conn)
        except OSError:
            pass
        finally:
            conn.close()
            server.close()

    threading.Thread(target=run, daemon=True).start()
    return server.getsockname()[1]


def test_a_cgminer_reply_is_capped_in_size(monkeypatch):
    def flood(conn):
        block = b"x" * 65536
        for _ in range(40):  # 2.5 MiB
            conn.sendall(block)

    monkeypatch.setattr(machines_api, "CGMINER_PORT", _serve(flood))
    with pytest.raises(IntegrationError) as err:
        machines_api._ask_cgminer("127.0.0.1", "summary", timeout=5)  # noqa: SLF001
    assert err.value.kind == "bad_response" and "too large" in str(err.value)


def test_a_cgminer_reply_is_capped_in_time(monkeypatch):
    import time

    def trickle(conn):
        for _ in range(100):
            conn.sendall(b"x")
            time.sleep(0.05)

    monkeypatch.setattr(machines_api, "CGMINER_PORT", _serve(trickle))
    started = time.monotonic()
    with pytest.raises(IntegrationError):
        machines_api._ask_cgminer("127.0.0.1", "summary", timeout=0.5)  # noqa: SLF001
    assert time.monotonic() - started < 2


# ---------------------------------------------------------------- SEC-12


def test_a_remembered_session_has_an_absolute_end(api_conn):
    from app.services import auth as auth_service

    h = build_harness(api_conn)
    make_user(h, "owner")
    r = h.client.post("/api/auth/login",
                      json={"username": "owner", "password": PW, "remember": True})
    assert r.status_code == 200
    with h.session() as s:
        s.execute(update(UserSession).values(
            created_at=utcnow() - timedelta(days=auth_service.REMEMBER_MAX_DAYS - 10),
            expires_at=utcnow() + timedelta(days=2)))
        s.commit()
    assert h.client.get("/api/auth/me").status_code == 200
    with h.session() as s:  # renewed, but only up to the end
        sess = s.scalars(select(UserSession)).one()
        assert sess.expires_at <= auth_service.remembered_until(h.settings, sess)
        assert sess.expires_at - utcnow() < timedelta(days=11)
        s.execute(update(UserSession).values(
            created_at=utcnow() - timedelta(days=auth_service.REMEMBER_MAX_DAYS + 1),
            expires_at=utcnow() + timedelta(days=30)))
        s.commit()
    assert h.client.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------- SEC-14 / SEC-15


def test_the_action_password_hash_never_reaches_the_audit_log(db):
    user = User(username="o", display_name="O", password_hash="x", role=Role.ADMIN,
                control_password_hash="secret-hash")
    assert "control_password_hash" not in audit.snapshot(user)


def test_the_action_password_cant_be_the_sign_in_password(api_conn):
    h, csrf = signed_in(api_conn, "owner")
    r = h.client.put("/api/control/password", headers={"X-CSRF-Token": csrf},
                     json={"account_password": PW, "new_password": PW})
    assert (r.status_code, r.json()["detail"]) == (422, "same_as_sign_in_password")


# ---------------------------------------------------------------- ACC-02


def test_a_manual_entry_keeps_the_pool_income_of_other_days(api_conn):
    from tests.test_accounting import CTX, device, platform_id, rate

    h, csrf = signed_in(api_conn, "owner", require_action_password=False)
    with h.session() as s:
        today = accounting.business_today(s)
        config = accounting.make_day_context(s, today - timedelta(days=5))
        d1, d2 = today - timedelta(days=5), today - timedelta(days=1)
        dev = device(s, "Miner")
        rate(s, dev, mining_recognition=MiningRecognition.PLATFORM_REPORTED)
        start, end = config.start, config.start + timedelta(days=1)
        s.add(RevenueRecord(platform_id=platform_id(s, "kryptex"), source_record_id="pool-d1",
                            device_id=dev.id, stream=RevenueStream.MINING,
                            nature=RevenueNature.ACTUAL, source=RevenueSource.PLATFORM_REPORTED,
                            period_start=start, period_end=end, currency="USD",
                            gross_amount=D(10), fee_amount=D(0), net_amount=D(10),
                            usd_net_amount=D(10)))
        s.flush()
        distribution.recompute_range(s, CTX, d1, d1)
        s.commit()
        dev_id = dev.id
    r = h.client.post("/api/mining/manual", headers={"X-CSRF-Token": csrf}, json={
        "device_id": dev_id, "day": d2.isoformat(), "amount": "3", "currency": "USD"})
    assert r.status_code == 201, r.text
    with h.session() as s:
        distribution.recompute_range(s, CTX, d1, d2)  # any later sync pass does this
        rows = {p.day: p for p in s.scalars(select(DailyDevicePnl).where(
            DailyDevicePnl.device_id == dev_id, DailyDevicePnl.day.in_([d1, d2])))}
        assert rows[d1].mining_revenue_actual == D(10)
        assert rows[d2].mining_revenue_actual == D(3)


# ---------------------------------------------------------------- SIM-15 / SIM-16


def _enrol_and_report(api_conn, name):
    h, csrf = signed_in(api_conn, "owner", require_action_password=False)
    made = h.client.post("/api/machines/code", headers={"X-CSRF-Token": csrf}, json={"name": name})
    assert made.status_code == 200, made.text
    bare = build_harness(api_conn).client
    token = bare.post("/api/agent/enroll", json={"code": made.json()["code"],
                                                 "hostname": "brooklyn-box"}).json()["token"]
    r = bare.post("/api/telemetry", headers={"Authorization": f"Bearer {token}"},
                  json={"gpus": [{"index": 0, "name": "NVIDIA GeForce RTX 3080"}]})
    assert r.status_code == 202, r.text
    [machine] = h.client.get("/api/monitoring").json()["devices"]
    return machine["name"]


def test_the_name_typed_when_adding_a_machine_is_kept(api_conn):
    assert _enrol_and_report(api_conn, "Rig NY-1") == "Rig NY-1"


def test_an_unnamed_machine_still_takes_its_cards_name(api_conn):
    assert _enrol_and_report(api_conn, None) == "RTX 3080 1x"


@pytest.mark.parametrize("hosts", [["localhost"], ["127.0.0.1", "localhost:8080"], ["[::1]"]])
def test_the_install_command_never_points_at_this_computer(hosts):
    from app.api import agent_files

    settings = Settings(_env_file=None, app_env="test", public_base_url="https://localhost",
                        allowed_hosts=hosts)
    assert agent_files.panel_url(settings) is None
    settings = Settings(_env_file=None, app_env="test", public_base_url="http://x",
                        allowed_hosts=[*hosts, "gpu.example.com"])
    assert agent_files.panel_url(settings) == "https://gpu.example.com"

