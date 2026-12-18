from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import AppSettings, AuditCtx, CurrentPrincipal, client_ip
from app.core.security import ROLE_PERMISSIONS, verify_password
from app.db.session import DbSession
from app.schemas.auth import ChangePasswordIn, LoginIn, MeOut, UserOut
from app.services import audit
from app.services import auth as auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(response: Response, settings, token: str, remember: bool) -> None:  # noqa: ANN001
    # Without "stay signed in" the browser forgets it on closing.
    max_age = settings.session_remember_days * 86400 if remember else None
    response.set_cookie(
        settings.session_cookie_name, token, max_age=max_age, path="/",
        httponly=True, secure=settings.is_production, samesite="strict",
    )


def _me(settings, user, sess) -> MeOut:  # noqa: ANN001
    return MeOut(
        user=UserOut.model_validate(user),
        permissions=sorted(p.value for p in ROLE_PERMISSIONS[user.role]),
        csrf_token=auth_service.csrf_token_for(settings, sess),
        session_expires_at=sess.expires_at,
    )


@router.post("/login", response_model=MeOut)
def login(body: LoginIn, request: Request, response: Response, db: DbSession,
          settings: AppSettings) -> MeOut:
    try:
        new = auth_service.login(
            db, settings, body.username, body.password, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            request_id=getattr(request.state, "request_id", None),
            remember=body.remember,
        )
    except auth_service.ThrottledError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, detail="too_many_attempts",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except auth_service.AuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials") from exc

    _set_cookie(response, settings, new.session_token, body.remember)
    return _me(settings, new.user, new.session)


@router.get("/me", response_model=MeOut)
def me(principal: CurrentPrincipal, request: Request, response: Response, db: DbSession,
       settings: AppSettings) -> MeOut:
    if principal.session.remember:
        auth_service.renew_remembered(db, settings, principal.session)
        _set_cookie(response, settings, request.cookies[settings.session_cookie_name], True)
    return _me(settings, principal.user, principal.session)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(principal: CurrentPrincipal, db: DbSession, settings: AppSettings,
           ctx: AuditCtx) -> Response:
    auth_service.revoke_session(db, principal.session)
    audit.record(db, ctx, "logout", "user", principal.user.id)
    db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(settings.session_cookie_name, path="/",
                           secure=settings.is_production, httponly=True, samesite="strict")
    return response


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: ChangePasswordIn, principal: CurrentPrincipal, db: DbSession,
                    settings: AppSettings, ctx: AuditCtx) -> None:
    if not verify_password(principal.user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_current_password")
    try:
        auth_service.set_password(db, settings, ctx, principal.user, body.new_password,
                                  keep_session_hash=principal.session.token_hash)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
