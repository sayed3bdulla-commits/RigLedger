"""CSV import of actual revenue, e.g. a Clore dashboard earnings export.

No export format is documented, so the columns are chosen by the user after a preview; nothing
assumes a layout. Importing twice can't duplicate: each row's source id comes from its own values.
Imported actual rental revenue replaces estimates that fall inside its period.
"""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Platform, RevenueRecord
from app.models.common import RevenueNature, RevenueSource, RevenueStream
from app.services import settings as cfg_service

MAX_ROWS = 20000


class ImportError_(Exception):  # noqa: N801
    pass


@dataclass
class Mapping:
    date: str
    amount: str
    currency: str | None = None
    default_currency: str | None = None
    fee: str | None = None
    end_date: str | None = None
    record_id: str | None = None


@dataclass
class Parsed:
    columns: list[str]
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    duplicates: int = 0


def _dialect(text: str) -> type[csv.Dialect] | csv.Dialect:
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def columns(text: str) -> list[str]:
    reader = csv.reader(io.StringIO(text), _dialect(text))
    return [c.strip() for c in next(reader, [])]


def _when(value: str) -> datetime:
    value = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        # Ambiguous forms like 03/04/2026 are refused rather than guessed.
        raise ValueError(f"unreadable date {value!r}; use YYYY-MM-DD") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _number(value: str, name: str) -> Decimal:
    cleaned = value.strip().replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"unreadable {name} {value!r}") from None


def parse(db: Session, text: str, mapping: Mapping, platform_id: int, device_id: int) -> Parsed:
    cols = columns(text)
    for needed in filter(
        None,
        (
            mapping.date,
            mapping.amount,
            mapping.currency,
            mapping.fee,
            mapping.end_date,
            mapping.record_id,
        ),
    ):
        if needed not in cols:
            raise ImportError_(f"column {needed!r} is not in the file")
    if not mapping.currency and not mapping.default_currency:
        raise ImportError_("choose a currency column or a default currency")
    result = Parsed(columns=cols)
    reader = csv.DictReader(io.StringIO(text), dialect=_dialect(text))
    reader.fieldnames = cols
    next(reader, None)  # header
    for line, raw in enumerate(reader, start=2):
        if line - 1 > MAX_ROWS:
            raise ImportError_(f"the file has more than {MAX_ROWS} rows")
        if not any((v or "").strip() for k, v in raw.items() if k):
            continue
        try:
            start = _when(raw[mapping.date])
            end = (
                _when(raw[mapping.end_date])
                if mapping.end_date and raw[mapping.end_date].strip()
                else start + timedelta(days=1)
            )
            gross = _number(raw[mapping.amount], "amount")
            fee = (
                _number(raw[mapping.fee], "fee")
                if mapping.fee and raw[mapping.fee].strip()
                else Decimal(0)
            )
            currency = (
                raw[mapping.currency].strip().upper()
                if mapping.currency
                else str(mapping.default_currency).strip().upper()
            )
            if gross < 0 or fee < 0:
                raise ValueError("negative amount")
            if end < start:
                raise ValueError("end before start")
            if not currency:
                raise ValueError("no currency")
        except (ValueError, AttributeError) as exc:
            result.errors.append({"line": line, "error": str(exc)})
            continue
        given = raw[mapping.record_id].strip() if mapping.record_id else ""
        identity = given or "|".join(
            (start.isoformat(), end.isoformat(), str(gross), str(fee), currency)
        )
        source_id = f"csv:{device_id}:{hashlib.sha256(identity.encode()).hexdigest()[:40]}"
        row = {
            "line": line,
            "source_id": source_id,
            "start": start,
            "end": end,
            "gross": gross,
            "fee": fee,
            "currency": currency,
        }
        if db.scalar(
            select(RevenueRecord.id).where(
                RevenueRecord.platform_id == platform_id,
                RevenueRecord.source_record_id == source_id,
            )
        ):
            result.duplicates += 1
        elif any(r["source_id"] == source_id for r in result.rows):
            result.duplicates += 1
        else:
            result.rows.append(row)
    return result


def commit(
    db: Session,
    parsed: Parsed,
    platform_id: int,
    device_id: int,
    stream: RevenueStream,
    user_id: int | None,
) -> dict[str, int]:
    superseded = 0
    no_rate = 0
    for row in parsed.rows:
        net = row["gross"] - row["fee"]
        conv = cfg_service.to_usd(db, net, row["currency"], row["end"])
        if conv is None:
            no_rate += 1
        rec = RevenueRecord(
            platform_id=platform_id,
            source_record_id=row["source_id"],
            device_id=device_id,
            stream=stream,
            nature=RevenueNature.ACTUAL,
            source=RevenueSource.CSV_IMPORT,
            period_start=row["start"],
            period_end=row["end"],
            currency=row["currency"],
            gross_amount=row["gross"],
            fee_amount=row["fee"],
            net_amount=net,
            fx_rate_id=conv[1] if conv else None,
            usd_net_amount=conv[0] if conv else None,
            created_by=user_id,
            notes=f"CSV import, line {row['line']}",
        )
        db.add(rec)
        db.flush()
        for est in db.scalars(
            select(RevenueRecord).where(
                RevenueRecord.device_id == device_id,
                RevenueRecord.stream == stream,
                or_(
                    RevenueRecord.nature == RevenueNature.ESTIMATE,
                    RevenueRecord.source == RevenueSource.PLATFORM_REPORTED,  # wallet credits
                ),
                RevenueRecord.superseded_by_id.is_(None),
                RevenueRecord.period_start >= row["start"],
                RevenueRecord.period_end <= row["end"],
            )
        ):
            est.superseded_by_id = rec.id
            superseded += 1
    db.flush()
    return {
        "imported": len(parsed.rows),
        "duplicates": parsed.duplicates,
        "errors": len(parsed.errors),
        "estimates_replaced": superseded,
        "without_fx_rate": no_rate,
    }


def platform_id_for(db: Session, code: str) -> int | None:
    return db.scalar(select(Platform.id).where(Platform.code == code))
