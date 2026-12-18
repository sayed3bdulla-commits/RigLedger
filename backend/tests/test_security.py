from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.core.security import (
    Permission,
    has_permission,
    hash_password,
    hash_token,
    validate_password_strength,
    verify_password,
)
from app.models.common import Role
from app.services.audit import diff, to_jsonable
from app.services.auth import csrf_token_for, csrf_valid


class TestPasswords:
    def test_hash_is_argon2id_and_verifies(self):
        h = hash_password("correct horse battery")
        assert h.startswith("$argon2id$")
        assert verify_password(h, "correct horse battery")
        assert not verify_password(h, "wrong")

    def test_missing_hash_never_verifies(self):
        assert not verify_password(None, "anything")

    def test_garbage_hash_does_not_raise(self):
        assert not verify_password("not-a-hash", "x")

    @pytest.mark.parametrize(
        ("password", "reason"),
        [
            ("short", "at least"),
            ("admin-password-123", "username"),
            ("aaaaaaaaaaaaaaab", "repetitive"),
        ],
    )
    def test_weak_passwords_rejected(self, password, reason):
        with pytest.raises(ValueError, match=reason):
            validate_password_strength(password, 12, "admin")

    def test_good_password_accepted(self):
        validate_password_strength("Gpu-rigs-2026!", 12, "admin")


class TestPermissions:
    @pytest.mark.parametrize(
        ("role", "allowed"),
        [
            (Role.VIEWER, {Permission.VIEW}),
            (Role.EDITOR, {Permission.VIEW, Permission.EDIT_OPERATIONS}),
            (Role.PARTNER_MANAGER, {Permission.VIEW, Permission.MANAGE_PARTNERS}),
            (Role.ADMIN, set(Permission)),
        ],
    )
    def test_role_matrix(self, role, allowed):
        assert {p for p in Permission if has_permission(role, p)} == allowed


class TestCsrf:
    settings = Settings(_env_file=None, secret_key="k" * 40)

    def sess(self, token):
        return SimpleNamespace(token_hash=hash_token(token))

    def test_stable_per_session_and_distinct_across_sessions(self):
        a, b = self.sess("a"), self.sess("b")
        assert csrf_token_for(self.settings, a) == csrf_token_for(self.settings, a)
        assert csrf_token_for(self.settings, a) != csrf_token_for(self.settings, b)

    def test_depends_on_secret_key(self):
        other = Settings(_env_file=None, secret_key="z" * 40)
        s = self.sess("a")
        assert csrf_token_for(self.settings, s) != csrf_token_for(other, s)

    def test_validation(self):
        s = self.sess("a")
        assert csrf_valid(self.settings, s, csrf_token_for(self.settings, s))
        assert not csrf_valid(self.settings, s, None)
        assert not csrf_valid(self.settings, s, "")
        assert not csrf_valid(self.settings, s, csrf_token_for(self.settings, self.sess("b")))


class TestAuditHelpers:
    def test_decimal_kept_exact(self):
        assert to_jsonable({"amount": Decimal("0.10000000")}) == {"amount": "0.10000000"}

    def test_enum_and_nested(self):
        assert to_jsonable([Role.ADMIN, (1, None)]) == ["admin", [1, None]]

    def test_diff_only_changed_keys(self):
        assert diff({"a": 1, "b": 2}, {"a": 1, "b": 3}) == ({"b": 2}, {"b": 3})
