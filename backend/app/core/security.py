"""Password hashing (Argon2id), random tokens, token hashing and role permissions."""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections.abc import Callable
from enum import StrEnum

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.models.common import Role

# argon2-cffi defaults follow RFC 9106's "low memory" profile (Argon2id, t=3, m=64 MiB, p=4).
# Kept as they are: lowering them would weaken every stored hash. The memory is bounded instead by
# letting only a few hashes run at once (below).
_hasher = PasswordHasher()

# Verified against when the username does not exist, so response time does not reveal
# whether an account exists.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(32))

# Each hash or check holds 64 MiB for a moment. Without a limit a burst of sign-in requests (no
# account needed: an unknown name is checked against the dummy hash) runs one per worker thread at
# once, 40 x 64 MiB, far past the API's memory limit. Two at a time is 128 MiB. A request that
# gets no turn within HASH_WAIT_SECONDS is refused with HashingBusyError (503, try again).
MAX_CONCURRENT_HASHES = 2
HASH_WAIT_SECONDS = 5.0
_hash_slots = threading.BoundedSemaphore(MAX_CONCURRENT_HASHES)


class HashingBusyError(RuntimeError):
    """Every password-hashing slot stayed taken: the server is busy, try again shortly."""


def _in_a_slot[T](work: Callable[[], T]) -> T:
    if not _hash_slots.acquire(timeout=HASH_WAIT_SECONDS):
        raise HashingBusyError("password hashing is busy")
    try:
        return work()
    finally:
        _hash_slots.release()


def hash_password(password: str) -> str:
    return _in_a_slot(lambda: _hasher.hash(password))


def verify_password(password_hash: str | None, password: str) -> bool:
    def check() -> bool:
        try:
            return (_hasher.verify(password_hash or _DUMMY_HASH, password)
                    and password_hash is not None)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    return _in_a_slot(check)


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def validate_password_strength(password: str, min_length: int, username: str = "") -> None:
    """Raise ValueError with a user-facing reason if the password is unacceptable."""
    if len(password) < min_length:
        raise ValueError(f"password must be at least {min_length} characters")
    if len(password) > 256:
        raise ValueError("password is too long")
    # A name of one or two letters would rule out most passwords, so it's checked from three.
    if len(username) >= 3 and username.lower() in password.lower():
        raise ValueError("password must not contain the username")
    if len(set(password)) < 5:
        raise ValueError("password is too repetitive")


def new_token() -> str:
    """256-bit URL-safe random token."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are stored only as SHA-256 hashes (they are high-entropy, so no salt needed)."""
    return hashlib.sha256(token.encode()).hexdigest()


class Permission(StrEnum):
    VIEW = "view"  # read dashboards, reports
    EDIT_OPERATIONS = "edit_operations"  # devices, expenses, manual revenue, tariffs
    MANAGE_PARTNERS = "manage_partners"  # partners, contributions, ownership, withdrawals
    ADMIN = "admin"  # users, settings, API keys, backups


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset({Permission.VIEW}),
    Role.EDITOR: frozenset({Permission.VIEW, Permission.EDIT_OPERATIONS}),
    Role.PARTNER_MANAGER: frozenset({Permission.VIEW, Permission.MANAGE_PARTNERS}),
    Role.ADMIN: frozenset(Permission),
}


def has_permission(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]
