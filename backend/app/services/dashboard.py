"""How fresh a platform's status snapshot must be to describe "now"."""

from __future__ import annotations

from datetime import timedelta

STALE_AFTER = timedelta(hours=3)  # a snapshot older than this no longer describes "now"
