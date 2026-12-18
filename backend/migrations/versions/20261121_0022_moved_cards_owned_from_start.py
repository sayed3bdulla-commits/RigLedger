"""Give a moved card its new project's owners from its start.

A card the panel recorded only on or after a machine's move day belongs to the project it moved
to for its whole life. The owner's partners table showed earlier days' shares going to the
old partners, which such a leftover split would explain (it was inferred, not seen). For each machine's latest move
(read from the audit log), such a card's split is dropped when it has more than one version; the
sync that the install runs straight after sets the project's split from the start and recomputes
the last seven days of shares. Each change is written to the audit log.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-21
"""

import json
from datetime import date
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0022"
down_revision: Union[str, Sequence[str], None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    moves = conn.execute(sa.text(
        "SELECT DISTINCT ON (entity_id) entity_id, new_values FROM audit_log"
        " WHERE entity_type = 'device' AND new_values ? 'moved_to_project'"
        " ORDER BY entity_id, id DESC"
    )).all()
    for entity_id, values in moves:
        assets = conn.execute(sa.text(
            "SELECT a.id, g.id FROM assets a JOIN device_gpus g ON g.id = a.device_gpu_id"
            " WHERE g.device_id = :d AND a.project_id = :p AND g.installed_on >= :start"
            " AND (SELECT count(DISTINCT effective_from) FROM ownership_shares s"
            "      WHERE s.asset_id = a.id) > 1"
        ), {"d": int(entity_id), "p": int(values["moved_to_project"]),
            "start": date.fromisoformat(values["from"])}).all()
        for asset_id, card_id in assets:
            conn.execute(sa.text(
                "DELETE FROM partner_allocations WHERE ownership_share_id IN"
                " (SELECT id FROM ownership_shares WHERE asset_id = :a)"
            ), {"a": asset_id})
            conn.execute(sa.text("DELETE FROM ownership_shares WHERE asset_id = :a"),
                         {"a": asset_id})
            conn.execute(sa.text(
                "INSERT INTO audit_log (action, entity_type, entity_id, new_values, request_id)"
                " VALUES ('update', 'asset', :id, CAST(:new AS jsonb), 'migration-0022')"
            ), {"id": str(asset_id), "new": json.dumps(
                {"ownership": "reset to its project's split from the start", "card": card_id})})


def downgrade() -> None:
    pass  # the split it drops was the wrong one; the next sync sets the right one
