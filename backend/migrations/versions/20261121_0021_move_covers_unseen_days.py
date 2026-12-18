"""Repair machines already moved to a project from a date.

The first version of the move left behind the days before the panel had recorded the machine's
card: with no card on record, a day goes to the whole-machine asset, which stays with the old
project. The move now takes the project's first card on record back to cover those days. This
does the same for each machine's latest move, read from the audit log, and writes what it changed
to the audit log. The hourly sync then recomputes the last seven days of partner shares.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-21
"""

import json
from datetime import date, timedelta
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0021"
down_revision: Union[str, Sequence[str], None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _covered(rows: list[dict], day: date) -> bool:
    return any((r["installed_on"] is None or r["installed_on"] <= day)
               and (r["removed_on"] is None or r["removed_on"] > day) for r in rows)


def upgrade() -> None:
    conn = op.get_bind()
    moves = conn.execute(sa.text(
        "SELECT DISTINCT ON (entity_id) entity_id, new_values FROM audit_log"
        " WHERE entity_type = 'device' AND new_values ? 'moved_to_project'"
        " ORDER BY entity_id, id DESC"
    )).all()
    today = conn.execute(sa.text("SELECT current_date")).scalar_one()
    for entity_id, values in moves:
        device_id, project_id = int(entity_id), int(values["moved_to_project"])
        start = date.fromisoformat(values["from"])
        rows = [dict(r._mapping) for r in conn.execute(sa.text(
            "SELECT g.id, g.installed_on, g.removed_on, a.project_id FROM device_gpus g"
            " LEFT JOIN assets a ON a.device_gpu_id = g.id WHERE g.device_id = :d"
        ), {"d": device_id})]

        day = start
        while day <= today:
            if not _covered(rows, day):
                later = [r for r in rows if r["project_id"] == project_id
                         and r["installed_on"] is not None and r["installed_on"] > day]
                if not later:
                    break
                first = min(r["installed_on"] for r in later)
                for r in later:
                    if r["installed_on"] != first:
                        continue
                    conn.execute(sa.text(
                        "UPDATE device_gpus SET installed_on = :day WHERE id = :id"
                    ), {"day": day, "id": r["id"]})
                    conn.execute(sa.text(
                        "INSERT INTO audit_log (action, entity_type, entity_id, old_values,"
                        " new_values, request_id) VALUES ('update', 'device_gpu', :id,"
                        " CAST(:old AS jsonb), CAST(:new AS jsonb), 'migration-0021')"
                    ), {"id": str(r["id"]),
                        "old": json.dumps({"installed_on": first.isoformat()}),
                        "new": json.dumps({"installed_on": day.isoformat(),
                                           "why": "the machine was moved to its project from "
                                                  "this day"})})
                    r["installed_on"] = day
            day += timedelta(days=1)


def downgrade() -> None:
    pass  # the dates it set are the right ones; the audit log keeps the earlier values
