"""Shared schema types."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import PlainSerializer

# Decimal that always serialises to JSON as a fixed-point string: Decimal("0E-8") from a
# NUMERIC(20,8) zero becomes "0.00000000", never scientific notation, so spreadsheets and
# clients that parse decimal strings exactly read it correctly.
Dec = Annotated[
    Decimal, PlainSerializer(lambda d: format(d, "f"), return_type=str, when_used="json")
]
