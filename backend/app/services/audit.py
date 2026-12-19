"""Audit trail helper. Every change to users, settings or financial data goes through
`record()` in the same transaction as the change itself, so a change without an audit row
cannot be committed by application code."""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import AuditLog

# Never written to the audit log, even if present on the entity.
SENSITIVE_FIELDS = frozenset(
    {"password_hash", "token_hash", "csrf_token_hash", "agent_token_hash",
     "credentials_encrypted", "enroll_code_hash", "control_password_hash"}
)


@dataclass(frozen=True)
class AuditContext:
    """Who/where for audit rows; built from the HTTP request or the CLI."""

    user_id: int | None = None
    ip_address: str | None = None
    request_id: str | None = None


def to_jsonable(value: Any) -> Any:
    """JSON-safe representation that keeps money exact (Decimal -> string)."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, uuid.UUID | bytes):
        return str(value) if isinstance(value, uuid.UUID) else "<bytes>"
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [to_jsonable(v) for v in value]
    return str(value)


def snapshot(entity: Any, fields: list[str] | None = None) -> dict[str, Any]:
    """Column values of an ORM object, minus sensitive fields."""
    columns = [c.key for c in inspect(entity).mapper.column_attrs]
    keys = [k for k in (fields or columns) if k not in SENSITIVE_FIELDS]
    return {k: to_jsonable(getattr(entity, k)) for k in keys}


def diff(old: dict[str, Any], new: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Only the keys whose values changed, as (old_values, new_values)."""
    changed = [k for k in new if old.get(k) != new.get(k)]
    return {k: old.get(k) for k in changed}, {k: new.get(k) for k in changed}


def record(
    db: Session,
    ctx: AuditContext,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    old_values: dict[str, Any] | None = None,
    new_values: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        user_id=ctx.user_id,
        action=action,
        entity_type=entity_type,
        entity_id=None if entity_id is None else str(entity_id),
        old_values=_strip(old_values),
        new_values=_strip(new_values),
        ip_address=ctx.ip_address,
        request_id=ctx.request_id,
    )
    db.add(entry)
    return entry


def _strip(values: dict[str, Any] | None) -> dict[str, Any] | None:
    if values is None:
        return None
    return {k: to_jsonable(v) for k, v in values.items() if k not in SENSITIVE_FIELDS}
