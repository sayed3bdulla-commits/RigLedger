"""Request-scoped dependencies: settings, current user, permission checks, audit context."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings
from app.core.security import Permission, has_permission, verify_password
from app.db.session import DbSession
from app.models import User, UserSession
from app.services import auth as auth_service
from app.services.audit import AuditContext

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "X-CSRF-Token"
ACTION_PASSWORD_HEADER = "X-Action-Password"  # noqa: S105
# These prove themselves another way: signing out changes nothing, and the rest take a password in
# their own request (the account's, or the action password itself).
OWN_PASSWORD = re.compile(r"^/api/(auth/(logout|change-password)|control/password)$")
# These only work something out and store nothing; they are POSTs for the size of what they're sent.
LOOKS_ONLY = re.compile(r"^/api/imports/revenue/(columns|preview)$")
# Reading the platforms again now (the header's "Refresh data") changes no figure by hand: the
# owner asked for it without the action password (2026-12-18). Login and permission still apply.
NO_ACTION_PASSWORD = re.compile(r"^/api/sync/run$")


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


AppSettings = Annotated[Settings, Depends(get_app_settings)]


def client_ip(request: Request) -> str | None:
    # In production uvicorn runs with --proxy-headers behind Nginx, which is its only client and
    # sets X-Forwarded-For itself, so request.client is the real client address.
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None  # e.g. a unix socket path; never store junk in INET columns


@dataclass(frozen=True)
class Principal:
    user: User
    session: UserSession


def _route_allows(request: Request, user: User) -> bool:
    """Whether every gate the matched route has (`require()`, `require_owner()`, at any depth)
    lets this user through: each such dependency carries its test as `allows`."""
    route = request.scope.get("route")
    stack = list(getattr(getattr(route, "dependant", None), "dependencies", []))
    while stack:
        dep = stack.pop()
        allows = getattr(dep.call, "allows", None)
        if allows is not None and not allows(user):
            return False
        stack.extend(dep.dependencies)
    return True


def throttled(exc: auth_service.ThrottledError) -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail="too_many_attempts",
                         headers={"Retry-After": str(exc.retry_after_seconds)})


def check_own_password(db: DbSession, settings: Settings, ctx: AuditContext, user: User,
                       given: str, detail: str = "wrong_current_password") -> None:
    """A signed-in user's own sign-in password, where a change asks for it: limited and recorded
    like the action password, so a stolen session can't be used to guess it."""
    try:
        auth_service.check_password_throttle(db, settings, auth_service.OWN_PASSWORD, user.id,
                                             ctx.ip_address)
    except auth_service.ThrottledError as exc:
        raise throttled(exc) from exc
    if not verify_password(user.password_hash, given):
        auth_service.record_password_failure(db, ctx, auth_service.OWN_PASSWORD, user.id)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=detail)


def _check_action_password(request: Request, db: DbSession, settings: Settings,
                           user: User) -> None:
    """Every change, on any page, by any account: checked here so a new button can't forget it.
    The account's permission for the route is checked first, so an account that may not make the
    change can't use the answer to test guesses; failures are limited and audited."""
    if not _route_allows(request, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="forbidden")
    action_hash = auth_service.action_password_hash(db)
    if action_hash is None:
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, detail="action_password_not_set")
    given = request.headers.get(ACTION_PASSWORD_HEADER)
    if not given:
        raise HTTPException(
            status.HTTP_428_PRECONDITION_REQUIRED, detail="action_password_required"
        )
    ip = client_ip(request)
    try:
        auth_service.check_password_throttle(db, settings, auth_service.ACTION_PASSWORD, user.id,
                                             ip)
    except auth_service.ThrottledError as exc:
        raise throttled(exc) from exc
    if not verify_password(action_hash, given):
        ctx = AuditContext(user.id, ip, getattr(request.state, "request_id", None))
        auth_service.record_password_failure(db, ctx, auth_service.ACTION_PASSWORD, user.id)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_password")


def current_principal(request: Request, db: DbSession, settings: AppSettings) -> Principal:
    token = request.cookies.get(settings.session_cookie_name)
    resolved = auth_service.resolve_session(db, settings, token) if token else None
    if resolved is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")
    sess, user = resolved
    if request.method not in SAFE_METHODS and not auth_service.csrf_valid(
        settings, sess, request.headers.get(CSRF_HEADER)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="csrf_failed")
    if (
        settings.require_action_password
        and request.method not in SAFE_METHODS
        and not OWN_PASSWORD.match(request.url.path)
        and not LOOKS_ONLY.match(request.url.path)
        and not NO_ACTION_PASSWORD.match(request.url.path)
    ):
        _check_action_password(request, db, settings, user)
    request.state.user_id = user.id
    return Principal(user, sess)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def require(permission: Permission):
    """Dependency factory: the current user must hold `permission`."""

    def _check(principal: CurrentPrincipal) -> Principal:
        if not has_permission(principal.user.role, permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="forbidden")
        return principal

    _check.allows = lambda user: has_permission(user.role, permission)  # see _route_allows
    return _check


def require_owner(principal: CurrentPrincipal) -> Principal:
    """Only the owner: user management (creating accounts, resetting passwords, roles, access).
    The action password gets lent to partners; holding it must not let one partner take over
    another's account or make accounts of their own."""
    if not principal.user.is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="owner_only")
    return principal


require_owner.allows = lambda user: user.is_owner  # see _route_allows


def audit_context(request: Request) -> AuditContext:
    return AuditContext(
        user_id=getattr(request.state, "user_id", None),
        ip_address=client_ip(request),
        request_id=getattr(request.state, "request_id", None),
    )


AuditCtx = Annotated[AuditContext, Depends(audit_context)]
