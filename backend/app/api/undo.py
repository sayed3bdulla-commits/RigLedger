"""Undo the last action, from Settings (services/undo.py). Like every change it asks for the action
password; only an admin can use it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.db.session import DbSession
from app.services import undo
from app.services.audit import to_jsonable

router = APIRouter(prefix="/api/undo", tags=["undo"])
Admin = Annotated[Principal, Depends(require(Permission.ADMIN))]


@router.get("/last")
def last(_: Admin, db: DbSession) -> dict:
    """The last action not undone yet, what it did, and whether it can be undone."""
    return {"last": to_jsonable(undo.last_action(db))}


class UndoIn(BaseModel):
    key: Annotated[str, Field(min_length=1, max_length=80)]


@router.post("")
def undo_last(body: UndoIn, _: Admin, db: DbSession, ctx: AuditCtx) -> dict:
    """Undo that action, if it is still the last one. Then the one before it is shown."""
    try:
        done = undo.undo_last(db, ctx, body.key)
    except (undo.UndoError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    return {"undone": to_jsonable(done), "last": to_jsonable(undo.last_action(db))}
