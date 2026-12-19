"""Login, throttling, server-side sessions, CSRF tokens and user management rules."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    hash_password,
    hash_token,
    new_token,
    password_needs_rehash,
    validate_password_strength,
    verify_password,
)
from app.core.timeutil import utcnow
from app.models import LoginAttempt, User, UserSession
from app.models.common import Role
from app.services import audit
from app.services.audit import AuditContext

UNSET: object = object()  # "argument not given" marker for optional updates

# Avoid a DB write on every request: last_seen_at is refreshed at most this often.
LAST_SEEN_RESOLUTION = timedelta(minutes=5)
# "Stay signed in" is renewed while the device is used, but a session never outlives this many
# days from its sign-in (or the remember period itself, if that is set longer).
REMEMBER_MAX_DAYS = 180


class AuthError(Exception):
    """Wrong credentials or inactive account (deliberately not distinguished)."""


class ThrottledError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("too many failed login attempts")
        self.retry_after_seconds = retry_after_seconds


class UserRuleError(ValueError):
    """A user-management request that would break a rule (e.g. remove the last admin)."""


@dataclass(frozen=True)
class NewSession:
    user: User
    session: UserSession
    session_token: str  # goes into the HttpOnly cookie; only its hash is stored
    csrf_token: str  # returned to the SPA, sent back in the X-CSRF-Token header
    expires_at: datetime


def normalize_username(username: str) -> str:
    return username.strip().lower()


# ---------------------------------------------------------------- throttling


def _failures_since(db: Session, since: datetime, *, username: str | None = None,
                    ip: str | None = None) -> tuple[int, datetime | None]:
    q = select(func.count(), func.min(LoginAttempt.attempted_at)).where(
        LoginAttempt.attempted_at >= since, LoginAttempt.success.is_(False)
    )
    if username is not None:
        q = q.where(LoginAttempt.username == username)
    if ip is not None:
        q = q.where(LoginAttempt.ip_address == ip)
    count, oldest = db.execute(q).one()
    return count, oldest


def _raise_throttled(now: datetime, oldest: datetime | None, window: timedelta) -> None:
    retry = int(((oldest or now) + window - now).total_seconds()) + 1
    # Clamp: never ask to wait longer than the window itself.
    raise ThrottledError(min(max(retry, 1), int(window.total_seconds())))


def check_throttle(db: Session, settings: Settings, username: str, ip: str | None) -> None:
    """Per address: too many failures from one address stop it, whatever name it tries. Per name:
    too many failures for one name stop the addresses that took part in them, but not an address
    with no failure in the window. Otherwise anyone could keep the owner out forever by typing five
    wrong passwords for their name every 15 minutes."""
    now = utcnow()
    window = timedelta(minutes=settings.login_window_minutes)
    since = now - window
    if ip:
        count, oldest = _failures_since(db, since, ip=ip)
        if count >= settings.login_max_failures_per_ip:
            _raise_throttled(now, oldest, window)
    count, oldest = _failures_since(db, since, username=username)
    if count >= settings.login_max_failures_per_user and (
            ip is None or _failures_since(db, since, ip=ip)[0] > 0):
        _raise_throttled(now, oldest, window)


# The same limits for a password typed by someone already signed in: the action password, or their
# own password where a change asks for it. Each failure is a login_attempts row under a key no
# username can be (usernames can't hold control characters), counted per account and per address.
ACTION_PASSWORD = "action"  # noqa: S105 (a kind of check, not a password)
OWN_PASSWORD = "own"  # noqa: S105
_KEY_MARK = "\x01"


def _check_key(kind: str, user_id: int) -> str:
    return f"{_KEY_MARK}{kind}:{user_id}"


def check_password_throttle(db: Session, settings: Settings, kind: str, user_id: int,
                            ip: str | None) -> None:
    """Raise ThrottledError while this account, or this address, has failed `kind` too often."""
    now = utcnow()
    window = timedelta(minutes=settings.login_window_minutes)
    since = now - window
    count, oldest = _failures_since(db, since, username=_check_key(kind, user_id))
    if count >= settings.login_max_failures_per_user:
        _raise_throttled(now, oldest, window)
    if ip:
        q = select(func.count(), func.min(LoginAttempt.attempted_at)).where(
            LoginAttempt.attempted_at >= since, LoginAttempt.success.is_(False),
            LoginAttempt.ip_address == ip, LoginAttempt.username.startswith(_KEY_MARK))
        count, oldest = db.execute(q).one()
        if count >= settings.login_max_failures_per_user * 2:
            _raise_throttled(now, oldest, window)


def record_password_failure(db: Session, ctx: AuditContext, kind: str, user_id: int) -> None:
    """Count the failure and leave a trace in the audit log; committed now, because the request
    answers with an error (which rolls back anything not committed)."""
    db.add(LoginAttempt(username=_check_key(kind, user_id), ip_address=ctx.ip_address,
                        success=False, attempted_at=utcnow()))
    audit.record(db, ctx, f"{kind}_password_failed", "user", user_id)
    db.commit()


# ---------------------------------------------------------------- login / sessions


def login(db: Session, settings: Settings, username: str, password: str, ip: str | None,
          user_agent: str | None, request_id: str | None = None,
          remember: bool = False) -> NewSession:
    # No username holds a control character, so one in a sign-in is only ever a wrong name; it is
    # replaced so a sign-in can never write under the keys the password checks count by.
    username = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else "\ufffd"
                       for ch in normalize_username(username))
    check_throttle(db, settings, username, ip)

    user = db.scalars(select(User).where(User.username == username)).one_or_none()
    ok = verify_password(user.password_hash if user else None, password)
    if not ok or user is None or not user.is_active:
        # Timestamped with the app clock (the same clock check_throttle compares against),
        # not the database server's now(), so clock skew can't distort lockouts.
        db.add(LoginAttempt(username=username[:64], ip_address=ip, success=False,
                            attempted_at=utcnow()))
        db.commit()
        raise AuthError("invalid username or password")

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    now = utcnow()
    session_token = new_token()
    expires_at = now + (timedelta(days=settings.session_remember_days) if remember
                        else timedelta(hours=settings.session_absolute_hours))
    sess = UserSession(token_hash=hash_token(session_token), user_id=user.id, remember=remember,
                       expires_at=expires_at, last_seen_at=now, created_at=now,
                       ip_address=ip, user_agent=(user_agent or "")[:512] or None)
    db.add(sess)
    db.add(LoginAttempt(username=username, ip_address=ip, success=True, attempted_at=now))
    user.last_login_at = now
    audit.record(db, AuditContext(user.id, ip, request_id), "login", "user", user.id)
    db.commit()
    return NewSession(user, sess, session_token, csrf_token_for(settings, sess), expires_at)


def resolve_session(db: Session, settings: Settings, session_token: str
                    ) -> tuple[UserSession, User] | None:
    """Return the live session + active user for a cookie token, or None."""
    now = utcnow()
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == hash_token(session_token))
    ).one_or_none()
    if row is None:
        return None
    sess, user = row
    idle_limit = sess.last_seen_at + timedelta(minutes=settings.session_idle_minutes)
    idle = idle_limit <= now and not sess.remember
    too_old = sess.remember and remembered_until(settings, sess) <= now
    if sess.revoked_at is not None or sess.expires_at <= now or idle or too_old:
        return None
    if not user.is_active:
        return None
    if now - sess.last_seen_at >= LAST_SEEN_RESOLUTION:
        sess.last_seen_at = now
        db.commit()
    return sess, user


def remembered_until(settings: Settings, sess: UserSession) -> datetime:
    """The latest a "stay signed in" session can last, however much it is used: sign in again
    after that."""
    longest = timedelta(days=max(REMEMBER_MAX_DAYS, settings.session_remember_days))
    return sess.created_at + longest


def renew_remembered(db: Session, settings: Settings, sess: UserSession) -> None:
    """A device in use stays signed in: the period restarts, at most once a day, but never past
    remembered_until."""
    full = timedelta(days=settings.session_remember_days)
    now = utcnow()
    if sess.remember and sess.expires_at - now < full - timedelta(days=1):
        renewed = min(now + full, remembered_until(settings, sess))
        if renewed > sess.expires_at:
            sess.expires_at = renewed
            db.commit()


def csrf_token_for(settings: Settings, sess: UserSession) -> str:
    """Per-session CSRF token: HMAC of the session's token hash. Stable for the session's
    life (works across tabs), unforgeable without SECRET_KEY, useless without the cookie."""
    key = settings.secret_key.get_secret_value().encode()
    return hmac.new(key, b"csrf:" + sess.token_hash.encode(), hashlib.sha256).hexdigest()


def csrf_valid(settings: Settings, sess: UserSession, token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(token, csrf_token_for(settings, sess))


def revoke_session(db: Session, sess: UserSession) -> None:
    sess.revoked_at = utcnow()


def revoke_user_sessions(db: Session, user_id: int, except_token_hash: str | None = None) -> int:
    q = update(UserSession).where(UserSession.user_id == user_id,
                                  UserSession.revoked_at.is_(None))
    if except_token_hash:
        q = q.where(UserSession.token_hash != except_token_hash)
    return db.execute(q.values(revoked_at=utcnow())).rowcount


# ---------------------------------------------------------------- user management


def _active_admin_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(
        User.role == Role.ADMIN, User.is_active.is_(True)))


def owner_of(db: Session) -> User | None:
    return db.scalars(select(User).where(User.is_owner)).first()


def action_password_hash(db: Session) -> str | None:
    """There is one, the owner's, whoever is acting."""
    owner = owner_of(db)
    return owner.control_password_hash if owner else None


def create_user(db: Session, settings: Settings, ctx: AuditContext, *, username: str,
                display_name: str, password: str, role: Role,
                partner_id: int | None = None) -> User:
    username = normalize_username(username)
    if db.scalar(select(func.count()).select_from(User).where(User.username == username)):
        raise UserRuleError("username already exists")
    validate_password_strength(password, settings.password_min_length, username)
    user = User(username=username, display_name=display_name.strip(),
                password_hash=hash_password(password), role=role, partner_id=partner_id,
                is_owner=role == Role.ADMIN and owner_of(db) is None)
    db.add(user)
    db.flush()
    audit.record(db, ctx, "create", "user", user.id, None, audit.snapshot(user))
    return user


def update_user(db: Session, ctx: AuditContext, user: User, *, display_name: str | None = None,
                role: Role | None = None, is_active: bool | None = None,
                partner_id: int | None | object = UNSET) -> User:
    before = audit.snapshot(user)
    removing_admin = user.role == Role.ADMIN and user.is_active and (
        (role is not None and role != Role.ADMIN) or is_active is False)
    if removing_admin and _active_admin_count(db) <= 1:
        raise UserRuleError("cannot remove or deactivate the last active admin")
    if removing_admin and user.is_owner:
        raise UserRuleError("the owner's account can't be demoted or deactivated")
    if display_name is not None:
        user.display_name = display_name.strip()
    if role is not None:
        user.role = role
    if is_active is not None:
        user.is_active = is_active
    if partner_id is not UNSET:
        user.partner_id = partner_id
    db.flush()
    old, new = audit.diff(before, audit.snapshot(user))
    if new:
        audit.record(db, ctx, "update", "user", user.id, old, new)
    # Losing privileges or access takes effect immediately.
    if "role" in new or new.get("is_active") is False:
        revoke_user_sessions(db, user.id)
    return user


def set_password(db: Session, settings: Settings, ctx: AuditContext, user: User,
                 new_password: str, *, keep_session_hash: str | None = None) -> None:
    validate_password_strength(new_password, settings.password_min_length, user.username)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = utcnow()
    revoke_user_sessions(db, user.id, except_token_hash=keep_session_hash)
    audit.record(db, ctx, "password_change", "user", user.id)
