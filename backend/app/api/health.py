from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.timeutil import utcnow
from app.db.session import DbSession

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
def liveness() -> dict[str, str]:
    """Process is up. Does not touch the database."""
    return {"status": "ok", "time": utcnow().isoformat()}


@router.get("/ready")
def readiness(db: DbSession) -> JSONResponse:
    """Process can serve requests: database reachable."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "down"})
    return JSONResponse(content={"status": "ok", "database": "up"})
