"""User administration (admin only)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import AppSettings, AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.models import Partner, User
from app.schemas.auth import PasswordResetIn, UserCreateIn, UserOut, UserUpdateIn
from app.services import auth as auth_service

router = APIRouter(prefix="/api/users", tags=["users"])
Admin = Annotated[Principal, Depends(require(Permission.ADMIN))]


def _get_user(db, user_id: int) -> User:  # noqa: ANN001
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="user_not_found")
    return user


def _guard_owner(target: User, principal: Principal) -> None:
    """The action password gets lent out: holding it for a moment can't take over the panel."""
    if target.is_owner and not principal.user.is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="owner_only")


def _check_partner(db, partner_id: int | None) -> None:  # noqa: ANN001
    if partner_id is not None and db.get(Partner, partner_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="partner_not_found")


@router.get("", response_model=list[UserOut])
def list_users(_: Admin, db: DbSession) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id)))


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, _: Admin, db: DbSession, settings: AppSettings,
                ctx: AuditCtx) -> User:
    _check_partner(db, body.partner_id)
    try:
        user = auth_service.create_user(
            db, settings, ctx, username=body.username, display_name=body.display_name,
            password=body.password, role=body.role, partner_id=body.partner_id,
        )
    except auth_service.UserRuleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdateIn, principal: Admin, db: DbSession,
                ctx: AuditCtx) -> User:
    user = _get_user(db, user_id)
    _guard_owner(user, principal)
    fields = body.model_dump(exclude_unset=True)
    if "partner_id" in fields:
        _check_partner(db, fields["partner_id"])
    try:
        auth_service.update_user(db, ctx, user, **fields)
    except auth_service.UserRuleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    return user


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(user_id: int, body: PasswordResetIn, principal: Admin, db: DbSession,
                   settings: AppSettings, ctx: AuditCtx) -> None:
    user = _get_user(db, user_id)
    _guard_owner(user, principal)
    try:
        auth_service.set_password(db, settings, ctx, user, body.new_password)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    db.commit()
