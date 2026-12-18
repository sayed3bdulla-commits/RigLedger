"""Lookups read once per database transaction: one page asks the same small questions (which
assets a project holds, a setting in force...) many times.

What is kept is dropped as soon as anything is written (after a flush) and when the transaction
ends, as `coin_value.ledger` is; with changes not flushed yet it isn't used at all, so a caller
never sees an answer older than what it changed. Callers give back copies of mutable answers."""

from __future__ import annotations

from collections.abc import Callable, Hashable
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

KEY = "memo"
ENABLED = True  # the equality tests turn it off to compare


def remember[T](db: Session, key: Hashable, make: Callable[[], T]) -> T:
    if not ENABLED or db.new or db.dirty or db.deleted:
        return make()
    store: dict[Hashable, Any] = db.info.get(KEY, {})
    if key in store:
        return store[key]
    value = make()  # may flush (autoflush), which drops what was kept: keep it after
    db.info.setdefault(KEY, {})[key] = value
    return value


@event.listens_for(Session, "after_flush")
def _written(session: Session, _context: Any) -> None:
    session.info.pop(KEY, None)


@event.listens_for(Session, "after_transaction_end")
def _ended(session: Session, _transaction: Any) -> None:
    session.info.pop(KEY, None)
