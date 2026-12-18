"""The GPU rental market page: every card the panel follows, and one card in detail."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.dashboard import _json
from app.api.deps import AuditCtx, Principal, require
from app.core.security import Permission
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.models import MarketCardPrice
from app.services import audit, market
from app.services.gpu_catalog import BY_KEY

router = APIRouter(prefix="/api/gpu-market", tags=["gpu-market"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]


@router.get("")
def cards(_: Viewer, db: DbSession) -> dict[str, Any]:
    return _json(market.market(db, utcnow()))


@router.get("/rental")
def rental(_: Viewer, db: DbSession) -> dict[str, Any]:
    """What renting each card costs, platform by platform."""
    return _json(market.rental(db, utcnow()))


@router.get("/{key}")
def card(key: str, _: Viewer, db: DbSession) -> dict[str, Any]:
    view = market.detail(db, key, utcnow())
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="card_not_found")
    return _json(view)


class PriceIn(BaseModel):
    usd: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


@router.put("/{key}/price")
def set_price(
    key: str, body: PriceIn, principal: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    """What the card really costs to buy, in place of NVIDIA's launch price."""
    if key not in BY_KEY:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="card_not_found")
    row = db.get(MarketCardPrice, key)
    before = {"usd": str(row.usd)} if row else None
    if row is None:
        row = MarketCardPrice(card=key, usd=body.usd, updated_at=utcnow())
        db.add(row)
    row.usd, row.updated_at, row.updated_by = body.usd, utcnow(), principal.user.id
    audit.record(
        db, ctx, "market.card_price", "market_card_prices", key, before, {"usd": str(body.usd)}
    )
    db.commit()
    return {"card": key, "usd": str(row.usd)}


@router.delete("/{key}/price")
def reset_price(key: str, _: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, str]:
    """Back to NVIDIA's launch price."""
    row = db.get(MarketCardPrice, key)
    if row is not None:
        audit.record(
            db,
            ctx,
            "market.card_price_reset",
            "market_card_prices",
            key,
            {"usd": str(row.usd)},
            None,
        )
        db.delete(row)
        db.commit()
    return {"status": "ok"}
