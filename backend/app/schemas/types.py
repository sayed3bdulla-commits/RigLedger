"""Shared schema types."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BeforeValidator, PlainSerializer

# Decimal that always serialises to JSON as a fixed-point string: Decimal("0E-8") from a
# NUMERIC(20,8) zero becomes "0.00000000", never scientific notation, so spreadsheets and
# clients that parse decimal strings exactly read it correctly.
Dec = Annotated[
    Decimal, PlainSerializer(lambda d: format(d, "f"), return_type=str, when_used="json")
]


def local_alias(v: object) -> object:
    """"BHD" from an older client is the local currency (round 6, one release)."""
    return "LOCAL" if isinstance(v, str) and v.strip().upper() == "BHD" else v


# USD or the install's own local currency, stored as the token "LOCAL" whatever it really is.
LocalOrUsd = Annotated[Literal["USD", "LOCAL"], BeforeValidator(local_alias)]
