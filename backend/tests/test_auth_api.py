"""Authentication, sessions, CSRF, throttling, roles and user administration via HTTP."""

import io
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app import cli
from app.core.timeutil import utcnow
from app.models import AuditLog, LoginAttempt, User, UserSession
from app.models.common import Role
from app.services import auth as auth_service
from app.services.audit import AuditContext
from tests.conftest import build_harness

pytestmark = pytest.mark.integration

PW = "Correct-Horse-42"


def make_user(api, username="admin", role=Role.ADMIN, password=PW, active=True) -> int:
    with api.session() as s:
        u = auth_service.create_user(
            s,
            api.settings,
            AuditContext(),
            username=username,
            display_name=username.title(),
            password=password,
            role=role,
        )
        u.is_active = active
        s.commit()
        return u.id


def login(api, username="admin", password=PW, **headers):
    return api.client.post(
        "/api/auth/login", json={"username": username, "password": password}, headers=headers
    )


def logged_in(api, username="admin", role=Role.ADMIN):
    make_user(api, username, role)
    r = login(api, username)
    assert r.status_code == 200, r.text
    return r.json()["csrf_token"]


class TestLogin:
    def test_success_sets_hardened_cookie_and_returns_csrf(self, api):
        make_user(api)
        r = login(api)
        assert r.status_code == 200
        body = r.json()
        assert body["user"]["username"] == "admin" and body["csrf_token"]
        assert "admin" in body["permissions"]
        cookie = r.headers["set-cookie"].lower()
        assert "gpu_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
        assert "password" not in r.text.lower()

    def test_without_stay_signed_in_the_browser_forgets_on_closing(self, api):
        make_user(api)
        cookie = login(api).headers["set-cookie"].lower()
        assert "max-age" not in cookie

    def test_stay_signed_in_lasts_past_the_idle_limit_and_renews_with_use(self, api):
        make_user(api)
        r = api.client.post(
            "/api/auth/login", json={"username": "admin", "password": PW, "remember": True}
        )
        seconds = api.settings.session_remember_days * 86400
        assert f"max-age={seconds}" in r.headers["set-cookie"].lower()
        with api.session() as s:
            row = s.scalars(select(UserSession)).one()
            # Away for a month: far past the idle limit, still inside the remembered period.
            row.last_seen_at = utcnow() - timedelta(days=30)
            row.expires_at = utcnow() + timedelta(days=60)
            s.commit()
        again = api.client.get("/api/auth/me")
        assert again.status_code == 200
        assert "max-age=" in again.headers["set-cookie"].lower()
        with api.session() as s:
            left = s.scalars(select(UserSession)).one().expires_at - utcnow()
            assert left > timedelta(days=api.settings.session_remember_days - 1)

    def test_an_ordinary_session_still_ends_at_the_idle_limit(self, api):
        make_user(api)
        login(api)
        with api.session() as s:
            s.scalars(select(UserSession)).one().last_seen_at = utcnow() - timedelta(days=2)
            s.commit()
        assert api.client.get("/api/auth/me").status_code == 401

    def test_changing_the_password_ends_a_remembered_session_elsewhere(self, api):
        uid = make_user(api)
        api.client.post(
            "/api/auth/login", json={"username": "admin", "password": PW, "remember": True}
        )
        with api.session() as s:
            auth_service.set_password(
                s, api.settings, AuditContext(), s.get(User, uid), "Another-Long-Pass-9"
            )
            s.commit()
        assert api.client.get("/api/auth/me").status_code == 401

    def test_username_is_case_insensitive(self, api):
        make_user(api)
        assert login(api, "  ADMIN ").status_code == 200

    @pytest.mark.parametrize("case", ["wrong_password", "unknown_user", "inactive"])
    def test_failures_are_indistinguishable(self, api, case):
        make_user(api, active=case != "inactive")
        username = "nobody" if case == "unknown_user" else "admin"
        password = "wrong-password-1" if case == "wrong_password" else PW
        r = login(api, username, password)
        assert r.status_code == 401 and r.json() == {"detail": "invalid_credentials"}
        assert "set-cookie" not in r.headers

    def test_attempts_are_recorded(self, api):
        make_user(api)
        login(api, password="nope-nope-nope")
        login(api)
        with api.session() as s:
            assert [
                a.success for a in s.scalars(select(LoginAttempt).order_by(LoginAttempt.id))
            ] == [False, True]

    def test_login_is_audited(self, api):
        uid = make_user(api)
        login(api)
        with api.session() as s:
            assert s.scalars(
                select(AuditLog).where(AuditLog.action == "login", AuditLog.user_id == uid)
            ).one()


class TestThrottling:
    def test_locked_after_5_failures_even_with_correct_password(self, api):
        make_user(api)
        for _ in range(5):
            assert login(api, password="bad-password-x").status_code == 401
        r = login(api)
        assert r.status_code == 429 and r.json()["detail"] == "too_many_attempts"
        assert 0 < int(r.headers["retry-after"]) <= 15 * 60

    def test_other_users_are_not_locked_by_one_users_failures(self, api):
        make_user(api)
        make_user(api, "viewer1", Role.VIEWER)
        for _ in range(5):
            login(api, password="bad-password-x")
        assert login(api, "viewer1").status_code == 200

    def test_ip_limit_across_usernames(self, api):
        make_user(api)
        for i in range(20):
            login(api, f"guess{i}", "bad-password-x")
        assert login(api).status_code == 429

    def test_old_failures_outside_window_do_not_count(self, api):
        make_user(api)
        for _ in range(5):
            login(api, password="bad-password-x")
        with api.session() as s:
            s.execute(update(LoginAttempt).values(attempted_at=utcnow() - timedelta(minutes=16)))
            s.commit()
        assert login(api).status_code == 200


class TestSessions:
    def test_me_requires_session(self, api):
        assert api.client.get("/api/auth/me").status_code == 401

    def test_me_returns_same_csrf_for_the_session(self, api):
        csrf = logged_in(api)
        assert api.client.get("/api/auth/me").json()["csrf_token"] == csrf

    def test_logout_revokes_session_server_side(self, api):
        csrf = logged_in(api)
        cookie = api.client.cookies.get("gpu_session")
        assert (
            api.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
        )
        api.client.cookies.set("gpu_session", cookie)  # replay the old cookie
        assert api.client.get("/api/auth/me").status_code == 401

    @pytest.mark.parametrize("field", ["expires_at", "last_seen_at"])
    def test_expired_or_idle_session_rejected(self, api, field):
        logged_in(api)
        past = utcnow() - timedelta(days=30)
        with api.session() as s:
            s.execute(update(UserSession).values({field: past}))
            s.commit()
        assert api.client.get("/api/auth/me").status_code == 401

    def test_deactivated_user_loses_access_immediately(self, api):
        logged_in(api)
        with api.session() as s:
            s.execute(update(User).values(is_active=False))
            s.commit()
        assert api.client.get("/api/auth/me").status_code == 401

    def test_session_token_stored_only_as_hash(self, api):
        logged_in(api)
        cookie = api.client.cookies.get("gpu_session")
        with api.session() as s:
            assert s.scalars(select(UserSession.token_hash)).one() != cookie


class TestCsrfAndOrigin:
    def test_mutation_without_csrf_rejected(self, api):
        logged_in(api)
        r = api.client.post("/api/auth/logout")
        assert r.status_code == 403 and r.json()["detail"] == "csrf_failed"

    def test_mutation_with_wrong_csrf_rejected(self, api):
        logged_in(api)
        assert (
            api.client.post("/api/auth/logout", headers={"X-CSRF-Token": "x" * 64}).status_code
            == 403
        )

    def test_cross_origin_post_rejected(self, api):
        make_user(api)
        r = login(api, Origin="https://evil.example")
        assert r.status_code == 403 and r.json()["detail"] == "origin_not_allowed"

    def test_cross_site_fetch_metadata_rejected(self, api):
        make_user(api)
        assert login(api, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403

    def test_trusted_origin_allowed(self, api):
        make_user(api)
        assert login(api, Origin=api.settings.public_base_url).status_code == 200

    def test_request_id_header(self, api):
        # Always the server's own (it keys the audit log and undo); the client's is kept apart.
        r = api.client.get("/api/health", headers={"X-Request-ID": "abc12345-req"})
        assert r.headers["x-request-id"] != "abc12345-req"
        assert r.headers["x-client-request-id"] == "abc12345-req"
        assert len(api.client.get("/api/health").headers["x-request-id"]) == 32


class TestActionPassword:
    ACTION = "Action-Words-Long-7"

    def setup_gate(self, api_conn):
        strict = build_harness(api_conn, require_action_password=True)
        make_user(strict)
        return strict, login(strict).json()["csrf_token"]

    def write(self, strict, csrf, password=None):
        headers = {"X-CSRF-Token": csrf}
        if password:
            headers["X-Action-Password"] = password
        return strict.client.post("/api/machines/code", json={"name": "Device"}, headers=headers)

    def set_password(self, strict, csrf):
        response = strict.client.put(
            "/api/control/password",
            json={"account_password": PW, "new_password": self.ACTION},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 200, response.text

    def test_nothing_changes_without_it_and_it_can_be_set_only_with_the_login_password(
        self, api_conn
    ):
        strict, csrf = self.setup_gate(api_conn)
        first = self.write(strict, csrf)
        assert (first.status_code, first.json()["detail"]) == (428, "action_password_not_set")
        wrong = strict.client.put(
            "/api/control/password",
            json={"account_password": "not-it", "new_password": self.ACTION},
            headers={"X-CSRF-Token": csrf},
        )
        assert wrong.status_code == 400
        self.set_password(strict, csrf)
        missing = self.write(strict, csrf)
        assert (missing.status_code, missing.json()["detail"]) == (428, "action_password_required")
        bad = self.write(strict, csrf, "Wrong-Words-Long-7")
        assert (bad.status_code, bad.json()["detail"]) == (400, "wrong_password")
        made = strict.client.get("/api/devices?include_archived=true")
        assert made.json() == []
        reply = self.write(strict, csrf, self.ACTION)
        assert reply.status_code == 200
        # The machine exists, hidden until its agent connects (enrolment.new_machine).
        assert reply.json()["device_id"]

    def test_looking_something_up_with_a_post_needs_no_password(self, api_conn):
        strict, csrf = self.setup_gate(api_conn)
        self.set_password(strict, csrf)
        headers = {"X-CSRF-Token": csrf}
        looked = strict.client.post("/api/imports/revenue/columns", json={"csv_text": "a,b\n1,2"},
                                    headers=headers)
        assert looked.status_code == 200, looked.text
        # Bringing the rows in from that same import is a change, and still asks.
        commit = strict.client.post("/api/imports/revenue/commit", json={}, headers=headers)
        assert commit.status_code == 428

    def test_refreshing_the_data_needs_no_password_but_the_login_and_permission(
        self, api_conn, monkeypatch
    ):
        from app.api import integrations as integrations_api

        ran = []
        monkeypatch.setattr(integrations_api.sync, "run_pass", lambda *_a, **_k: ran.append(1) or {
            "at": "now", "accounts": [], "prices": {}, "alerts": 0})
        strict, csrf = self.setup_gate(api_conn)
        self.set_password(strict, csrf)
        done = strict.client.post("/api/sync/run", headers={"X-CSRF-Token": csrf})
        assert done.status_code == 200, done.text
        assert ran == [1]
        # Any other change still asks for it.
        assert self.write(strict, csrf).json()["detail"] == "action_password_required"
        # Still a signed-in admin's button.
        anon = build_harness(api_conn, require_action_password=True)
        assert anon.client.post("/api/sync/run").status_code in (401, 403)
        viewer = build_harness(api_conn, require_action_password=True)
        token = logged_in(viewer, "watcher", Role.VIEWER)
        refused = viewer.client.post("/api/sync/run", headers={"X-CSRF-Token": token})
        assert refused.status_code == 403
        assert ran == [1]

    def test_reading_and_signing_out_need_no_password(self, api_conn):
        strict, csrf = self.setup_gate(api_conn)
        assert strict.client.get("/api/devices").status_code == 200
        out = strict.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        assert out.status_code == 204

    def partner(self, api_conn, strict, csrf):
        body = {
            "username": "ali",
            "display_name": "Ali",
            "password": "Own-Login-Pass-42",
            "role": "admin",
        }
        created = strict.client.post(
            "/api/users",
            json=body,
            headers={"X-CSRF-Token": csrf, "X-Action-Password": self.ACTION},
        )
        assert created.status_code == 201
        assert created.json()["is_owner"] is False
        other = build_harness(api_conn, require_action_password=True)
        response = other.client.post(
            "/api/auth/login", json={"username": "ali", "password": "Own-Login-Pass-42"}
        )
        assert "admin" in response.json()["permissions"]
        return other, response.json()["csrf_token"]

    def test_a_partner_acts_with_the_owners_password_and_loses_it_when_changed(self, api_conn):
        strict, csrf = self.setup_gate(api_conn)
        self.set_password(strict, csrf)
        other, their_csrf = self.partner(api_conn, strict, csrf)
        assert self.write(other, their_csrf).json()["detail"] == "action_password_required"
        assert self.write(other, their_csrf, self.ACTION).status_code == 200
        changed = strict.client.put(
            "/api/control/password",
            json={"account_password": PW, "new_password": "Next-Words-Long-8"},
            headers={"X-CSRF-Token": csrf},
        )
        assert changed.status_code == 200
        assert self.write(other, their_csrf, self.ACTION).json()["detail"] == "wrong_password"

    def test_holding_the_password_doesnt_let_a_partner_take_over(self, api_conn):
        strict, csrf = self.setup_gate(api_conn)
        self.set_password(strict, csrf)
        owner_id = strict.client.get("/api/auth/me").json()["user"]["id"]
        other, their_csrf = self.partner(api_conn, strict, csrf)
        headers = {"X-CSRF-Token": their_csrf, "X-Action-Password": self.ACTION}
        own_password = other.client.put(
            "/api/control/password",
            json={"account_password": "Own-Login-Pass-42", "new_password": "Their-Words-Long-9"},
            headers=headers,
        )
        assert own_password.status_code == 403
        reset = other.client.post(
            f"/api/users/{owner_id}/password",
            json={"new_password": "Their-Words-Long-9"},
            headers=headers,
        )
        assert reset.status_code == 403
        stop = other.client.patch(
            f"/api/users/{owner_id}", json={"is_active": False}, headers=headers
        )
        assert stop.status_code == 403


class TestProductionCookie:
    def test_host_prefixed_secure_cookie(self, api_conn):
        prod = build_harness(
            api_conn,
            app_env="production",
            public_base_url="https://testserver",
            allowed_hosts=["testserver"],
        )
        make_user(prod)
        r = login(prod, Origin="https://testserver")
        assert r.status_code == 200
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("__Host-gpu_session=")
        assert "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
        assert "max-age=31536000" in r.headers["strict-transport-security"]


class TestRolesAndUserAdmin:
    def test_viewer_cannot_manage_users(self, api):
        logged_in(api, "viewer1", Role.VIEWER)
        assert api.client.get("/api/users").status_code == 403

    def test_admin_lists_users(self, api):
        logged_in(api)
        users = api.client.get("/api/users").json()
        assert [u["username"] for u in users] == ["admin"]
        assert "password_hash" not in users[0]

    def test_create_user_validates_and_audits(self, api):
        csrf = logged_in(api)
        h = {"X-CSRF-Token": csrf}
        new = {"username": "viewer1", "display_name": "V", "password": PW, "role": "viewer"}
        weak = {**new, "password": "short"}
        assert api.client.post("/api/users", json=weak, headers=h).status_code == 422
        r = api.client.post("/api/users", json=new, headers=h)
        assert r.status_code == 201 and r.json()["role"] == "viewer"
        assert api.client.post("/api/users", json=new, headers=h).status_code == 409
        with api.session() as s:
            created = s.scalars(
                select(AuditLog).where(AuditLog.action == "create", AuditLog.entity_type == "user")
            ).all()
            entry = next(e for e in created if e.new_values["username"] == "viewer1")
            assert entry.user_id is not None  # the acting admin is recorded
            assert entry.new_values["username"] == "viewer1"
            assert "password_hash" not in entry.new_values

    def test_bad_username_rejected(self, api):
        csrf = logged_in(api)
        for name in ("   ", "a	b", "x" * 65):
            bad = {"username": name, "display_name": "x", "password": PW, "role": "viewer"}
            r = api.client.post("/api/users", json=bad, headers={"X-CSRF-Token": csrf})
            assert r.status_code == 422, name

    def test_any_username_in_any_language_and_length(self, api):
        csrf = logged_in(api)
        h = {"X-CSRF-Token": csrf}
        for name in ("سيد عبد الله", "s", "Mo Ali!"):
            body = {"username": f"  {name} ", "display_name": "x", "password": PW, "role": "viewer"}
            r = api.client.post("/api/users", json=body, headers=h)
            assert r.status_code == 201, r.text
            assert r.json()["username"] == name.lower()
        # Signing in takes the name as typed, in any case and with spaces around it.
        r = api.client.post("/api/auth/login", json={"username": " MO ALI! ", "password": PW})
        assert r.status_code == 200 and r.json()["user"]["username"] == "mo ali!"
        r = api.client.post("/api/auth/login", json={"username": "سيد عبد الله", "password": PW})
        assert r.status_code == 200

    @pytest.mark.parametrize("change", [{"is_active": False}, {"role": "viewer"}])
    def test_last_admin_cannot_be_removed(self, api, change):
        csrf = logged_in(api)
        me = api.client.get("/api/auth/me").json()["user"]["id"]
        r = api.client.patch(f"/api/users/{me}", json=change, headers={"X-CSRF-Token": csrf})
        assert r.status_code == 409

    def test_role_change_revokes_target_sessions(self, api, api_conn):
        csrf = logged_in(api)
        target = make_user(api, "editor1", Role.EDITOR)
        other = build_harness(api_conn)
        assert login(other, "editor1").status_code == 200
        r = api.client.patch(
            f"/api/users/{target}", json={"role": "viewer"}, headers={"X-CSRF-Token": csrf}
        )
        assert r.status_code == 200 and r.json()["role"] == "viewer"
        assert other.client.get("/api/auth/me").status_code == 401

    def test_admin_password_reset_revokes_target_sessions(self, api, api_conn):
        csrf = logged_in(api)
        target = make_user(api, "editor1", Role.EDITOR)
        other = build_harness(api_conn)
        login(other, "editor1")
        r = api.client.post(
            f"/api/users/{target}/password",
            json={"new_password": "Brand-New-Pass-9"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r.status_code == 204
        assert other.client.get("/api/auth/me").status_code == 401
        assert login(other, "editor1", "Brand-New-Pass-9").status_code == 200

    def test_change_own_password_keeps_current_session_only(self, api, api_conn):
        csrf = logged_in(api)
        second = build_harness(api_conn)
        login(second)
        h = {"X-CSRF-Token": csrf}
        bad = {"current_password": "wrong-one-123", "new_password": "Another-Pass-77"}
        assert api.client.post("/api/auth/change-password", json=bad, headers=h).status_code == 400
        good = {**bad, "current_password": PW}
        assert api.client.post("/api/auth/change-password", json=good, headers=h).status_code == 204
        assert api.client.get("/api/auth/me").status_code == 200
        assert second.client.get("/api/auth/me").status_code == 401


class TestCli:
    def test_create_admin_once(self, api):
        with api.session() as s:
            user = cli.create_admin(s, "Owner", "The Owner", PW)
            assert user.role == Role.ADMIN and user.username == "owner"
            with pytest.raises(auth_service.UserRuleError):
                cli.create_admin(s, "second", "Second", PW)
            assert cli.create_admin(s, "second", "Second", PW, allow_additional=True)

    def test_main_reads_password_from_stdin(self, api, monkeypatch, capsys):
        monkeypatch.setattr(cli, "get_sessionmaker", lambda: api.session)
        monkeypatch.setattr("sys.stdin", io.StringIO(PW + "\n"))
        assert cli.main(["create-admin", "--username", "boss", "--password-stdin"]) == 0
        assert "created admin 'boss'" in capsys.readouterr().out
        assert login(api, "boss").status_code == 200

    def test_main_rejects_weak_password(self, api, monkeypatch, capsys):
        monkeypatch.setattr(cli, "get_sessionmaker", lambda: api.session)
        monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
        assert cli.main(["create-admin", "--username", "boss", "--password-stdin"]) == 1
        assert "at least" in capsys.readouterr().err

    def test_interactive_prompt_must_match(self):
        answers = iter(["one-password-1", "two-password-2"])
        with pytest.raises(SystemExit, match="do not match"):
            cli._read_password(False, prompt=lambda _: next(answers))
