"""Background job, run hourly by a systemd timer: python -m app.worker

A database advisory lock means an overlapping run exits instead of doubling the work.
"""

from __future__ import annotations

import json
import sys

from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.services import sync


def main() -> int:
    settings = get_settings()
    with get_sessionmaker()() as db:
        if not db.scalar(text("select pg_try_advisory_lock(:k)"), {"k": sync.ADVISORY_LOCK}):
            print("another sync pass is running")
            return 0
        db.commit()
        try:
            summary = sync.run_pass(db, settings)
        finally:
            db.rollback()
            db.execute(text("select pg_advisory_unlock(:k)"), {"k": sync.ADVISORY_LOCK})
            db.commit()
    print(json.dumps({k: summary[k] for k in ("at", "accounts", "prices", "alerts")}, default=str))
    # A failed platform is reported in the panel; the job itself only fails if it couldn't run.
    return 0


if __name__ == "__main__":
    sys.exit(main())
