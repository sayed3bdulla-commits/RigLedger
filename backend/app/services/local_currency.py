"""The install's own local currency (round 6, 2026-12-19: «حرية اختيار اي عملة»).

All platform income is in USD; the one other currency the books know is "the local currency",
the one electricity, bills, partners' prices and sales can be entered in. Whatever it really is,
the database stores it under the token `LOCAL` (every currency column and `fx_rates.base`), so
choosing it never rewrites stored money. What it really is lives in the versioned settings table:

- `local_currency`: {code, name_en, name_ar, symbol_en, symbol_ar, decimals, subunit_en,
  subunit_ar}. Migration 0045 seeds it from the env (`LOCAL_CURRENCY*`), else Bahraini dinars.
  Decimals are 0-3: every local amount is rounded to 10^-decimals (the old 3-place BHD quantum);
  the sub-unit (fils, halala, cents) is 10^-decimals of it, none with 0 decimals.
- Its rate is the newest `fx_rates` row LOCAL -> USD (USD for one unit), entered by hand or, when
  `local_currency_auto_rate` is on, read once a day from open.er-api.com in the sync pass. A
  failed reading keeps the last rate and stops nothing.
- USD itself can be chosen (2 decimals): its rate is 1, no fx row needed.
- The code and the decimals are locked once anything is stored in LOCAL (an amount or a rate
  other than the seed): they would change what the stored figures mean. Names and signs can always
  change.
- "BHD" is still taken as LOCAL on input for one release (older clients); answers say LOCAL.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutil import utcnow
from app.models import (
    AppSetting,
    DailyDevicePnl,
    DeviceRate,
    ElectricityBill,
    ElectricityTariff,
    Expense,
    FxRate,
    PartnerElectricityPrice,
    PartnerInvoice,
    Rental,
    RevenueRecord,
    WalletSale,
    WalletSalePart,
)
from app.services import audit, memo
from app.services.audit import AuditContext

log = logging.getLogger(__name__)

LOCAL = "LOCAL"
USD = "USD"
ALIASES = ("BHD",)  # what older clients send for LOCAL
KEY = "local_currency"
AUTO_KEY = "local_currency_auto_rate"
SEED_SOURCE = "manual:peg_0.376"  # migration 0002's BHD peg, the only rate a new install has
MANUAL_SOURCE = "manual"
AUTO_SOURCE = "open.er-api"
AUTO_URL = "https://open.er-api.com/v6/latest/USD"
AUTO_EVERY = timedelta(days=1)
CODE_RE = re.compile(r"^[A-Z]{3}$")
MAX_NAME = 60
MAX_SYMBOL = 12
MAX_RATE = Decimal(10) ** 12  # USD for one unit; the column keeps 20 whole digits


class CurrencyError(ValueError):
    """`code` is what the API answers: bad_currency (422) or currency_in_use (409)."""

    def __init__(self, code: str, message: str = "", count: int | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.count = count


@dataclass(frozen=True)
class Currency:
    code: str
    name_en: str
    name_ar: str
    symbol_en: str
    symbol_ar: str
    decimals: int
    subunit_en: str | None
    subunit_ar: str | None

    @property
    def is_usd(self) -> bool:
        return self.code == USD

    @property
    def quantum(self) -> Decimal:
        """One unit of the last place: 0.001 for dinars, 0.01 for riyals, 1 with no decimals."""
        return Decimal(1).scaleb(-self.decimals)

    @property
    def subunit_factor(self) -> int | None:
        """Sub-units in one unit (1000 fils, 100 halala); None with no decimals or no name."""
        if self.decimals == 0 or not (self.subunit_en or self.subunit_ar):
            return None
        return 10 ** self.decimals

    def fields(self) -> dict[str, Any]:
        return asdict(self)


BAHRAINI_DINAR = Currency("BHD", "Bahraini dinars", "الدينار البحريني", "BD", "د.ب", 3, "fils",
                          "فلس")


US_DOLLAR = Currency("USD", "US dollars", "الدولار الأمريكي", "$", "$", 2, "cents", "سنت")


def seed_code(settings: Any) -> str:
    """The env's `LOCAL_CURRENCY`, upper case; "" when it is unset or not a currency code."""
    code = str(getattr(settings, "local_currency", "") or "").strip().upper()
    return code if CODE_RE.match(code) and code != LOCAL else ""


def seed_fields(settings: Any, code: str | None = None) -> dict[str, Any]:
    """What a new database starts with (migration 0045): `code` (default: the env's
    `LOCAL_CURRENCY`) with the env's names, signs and decimals; with no code, US dollars only.
    Kept loose: a bad env value falls back rather than stopping the upgrade."""
    code = (code if code is not None else seed_code(settings)) or USD
    if code == BAHRAINI_DINAR.code:
        base = BAHRAINI_DINAR
    elif code == USD:
        base = US_DOLLAR
    else:
        base = Currency(code, code, code, code, code, 2, None, None)
    decimals = getattr(settings, "local_currency_decimals", None)
    if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= 3:
        decimals = base.decimals
    if code == USD:
        decimals = 2

    def text(attr: str, default: str | None) -> str | None:
        value = str(getattr(settings, attr, None) or "").strip()
        return value or default

    sub_en = text("local_currency_subunit_en", base.subunit_en)
    sub_ar = text("local_currency_subunit_ar", base.subunit_ar)
    return Currency(
        code=code,
        name_en=text("local_currency_name_en", base.name_en) or code,
        name_ar=text("local_currency_name_ar", base.name_ar) or code,
        symbol_en=text("local_currency_symbol_en", base.symbol_en) or code,
        symbol_ar=text("local_currency_label_ar", base.symbol_ar) or code,
        decimals=decimals,
        subunit_en=sub_en if decimals else None,
        subunit_ar=sub_ar if decimals else None,
    ).fields()


def _from_value(value: Any) -> Currency:
    if not isinstance(value, dict):
        return BAHRAINI_DINAR
    try:
        return Currency(**{k: value.get(k) for k in Currency.__dataclass_fields__})
    except TypeError:
        return BAHRAINI_DINAR


def _latest_value(db: Session, key: str) -> Any:
    """The newest version of a setting, whatever its date (the currency is not effective-dated
    in practice: a later change names the same stored figures)."""
    return memo.remember(db, ("latest_setting", key), lambda: db.scalar(
        select(AppSetting.value).where(AppSetting.key == key)
        .order_by(AppSetting.effective_from.desc(), AppSetting.id.desc()).limit(1)))


def current(db: Session) -> Currency:
    """The local currency now; the Bahraini dinar on a database from before migration 0045."""
    return _from_value(_latest_value(db, KEY))


def auto_rate_on(db: Session) -> bool:
    return _latest_value(db, AUTO_KEY) is True


def normalize(code: str) -> str:
    """A currency as the API is sent it: "BHD" (older clients) is LOCAL."""
    up = str(code).strip().upper()
    return LOCAL if up in ALIASES else up


# ---------------------------------------------------------------- rates


def rate_row(db: Session, at: datetime | None = None) -> FxRate | None:
    """The newest LOCAL -> USD row published at or before `at` (now)."""
    from app.services import settings as cfg_service  # settings imports models only

    return cfg_service.fx_rate_at(db, LOCAL, USD, at or utcnow())


def usd_per_unit(db: Session, at: datetime | None = None) -> Decimal | None:
    """USD for one unit of the local currency; 1 when it is USD; None with no rate stored."""
    if current(db).is_usd:
        return Decimal(1)
    row = rate_row(db, at)
    return row.rate if row else None


def earliest_rate(db: Session) -> Decimal | None:
    """The first rate ever stored (a day before any rate uses it); 1 when it is USD."""
    if current(db).is_usd:
        return Decimal(1)
    return db.scalar(select(FxRate.rate).where(FxRate.base == LOCAL, FxRate.quote == USD)
                     .order_by(FxRate.as_of).limit(1))


def earliest_row(db: Session) -> FxRate | None:
    return db.scalar(select(FxRate).where(FxRate.base == LOCAL, FxRate.quote == USD)
                     .order_by(FxRate.as_of, FxRate.id).limit(1))


def has_rate(db: Session) -> bool:
    return earliest_rate(db) is not None


def entered(db: Session, currency: str) -> str:
    """The currency an amount is stored in: USD, or LOCAL ("BHD" from an older client). A local
    currency that is the dollar is stored as USD, so choosing a currency later reads it right."""
    code = normalize(currency)
    if code not in (USD, LOCAL):
        raise CurrencyError("bad_currency", "the currency is USD or the local currency")
    return USD if code == LOCAL and current(db).is_usd else code


def day_rate(db: Session, day: date) -> Decimal | None:
    """USD for one unit at the end of business day `day` (the rate the electricity page uses); a
    day before any stored rate uses the earliest; 1 for dollars; None with no rate at all."""
    from app.core.timeutil import accounting_day_bounds
    from app.services import settings as cfg_service

    if current(db).is_usd:
        return Decimal(1)

    def find() -> Decimal | None:
        config = cfg_service.accounting_config(db, utcnow())
        end = accounting_day_bounds(day, config.timezone, config.day_start_hour)[1]
        row = rate_row(db, end)
        return row.rate if row is not None else earliest_rate(db)

    return memo.remember(db, ("local_day_rate", day), find)


def amount_in_usd(db: Session, day: date, amount: Decimal, currency: str) -> Decimal | None:
    """An amount entered in `currency` (USD or LOCAL) in USD on business day `day`; None when it
    is local and no rate is stored at all."""
    if currency == USD:
        return amount
    rate = day_rate(db, day)
    return None if rate is None else amount * rate


def to_local(db: Session, usd: Decimal | None, rate: Decimal | None,
             q: Decimal | None = None) -> Decimal | None:
    """A USD figure in the local currency at `rate`, to its last place (or `q`, for a price per
    kWh). None when there is no figure or no rate."""
    if usd is None or not rate:
        return None
    return (Decimal(usd) / Decimal(rate)).quantize(q or current(db).quantum, rounding=ROUND_HALF_UP)


def rate_kind(source: str) -> str:
    """How a rate came: the seed's fixed peg, read by itself each day, or entered by hand."""
    if source == SEED_SOURCE:
        return "peg"
    return "auto" if source == AUTO_SOURCE else "manual"


def rate_view(db: Session) -> dict[str, Any] | None:
    """The rate now; `kind` "peg" is the seed's fixed peg (its `as_of` is a placeholder date)."""
    if current(db).is_usd:
        return {"usd_per_unit": "1", "as_of": None, "source": "usd", "kind": "usd", "id": None}
    row = rate_row(db)
    if row is None:
        return None
    return {"usd_per_unit": str(row.rate), "as_of": row.as_of.isoformat(), "source": row.source,
            "kind": rate_kind(row.source), "id": row.id}


# ---------------------------------------------------------------- in use


def in_use_count(db: Session) -> int:
    """Stored amounts that mean something in the local currency: electricity tariffs, expenses,
    bills, partners' prices, sales and their parts, manual income, rentals and rental prices in
    LOCAL, and invoices issued in it. Any of them locks the code and the decimals. A rate alone
    does not: it goes with the currency when the code changes."""
    counts = [
        select(func.count()).select_from(ElectricityTariff).where(
            ElectricityTariff.currency == LOCAL),
        select(func.count()).select_from(Expense).where(Expense.currency == LOCAL),
        select(func.count()).select_from(WalletSale).where(WalletSale.currency == LOCAL),
        select(func.count()).select_from(WalletSalePart).where(WalletSalePart.currency == LOCAL),
        select(func.count()).select_from(ElectricityBill).where(ElectricityBill.currency == LOCAL),
        select(func.count()).select_from(PartnerElectricityPrice).where(
            PartnerElectricityPrice.currency == LOCAL),
        select(func.count()).select_from(RevenueRecord).where(RevenueRecord.currency == LOCAL),
        select(func.count()).select_from(Rental).where(Rental.currency == LOCAL),
        select(func.count()).select_from(DeviceRate).where(
            DeviceRate.rental_price_currency == LOCAL),
    ]
    total = sum(int(db.scalar(q) or 0) for q in counts)
    if not current(db).is_usd:  # an invoice printed with the local currency's figures
        total += int(db.scalar(select(func.count()).select_from(PartnerInvoice).where(
            PartnerInvoice.voided_at.is_(None))) or 0)
    return total


def view(db: Session) -> dict[str, Any]:
    """GET /api/settings → `local_currency`."""
    cur = current(db)
    return {**cur.fields(), "subunit_factor": cur.subunit_factor, "is_usd": cur.is_usd,
            "rate": rate_view(db), "auto_rate": auto_rate_on(db), "in_use": in_use_count(db) > 0}


# ---------------------------------------------------------------- changes


def _text(body: dict[str, Any], key: str, limit: int, required: bool = True) -> str | None:
    value = body.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise CurrencyError("bad_currency", f"{key} is required")
        return None
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise CurrencyError("bad_currency", f"{key} must be text of at most {limit} characters")
    return value.strip()


def validate(body: dict[str, Any]) -> Currency:
    """The currency a PUT asks for; CurrencyError("bad_currency") when it can't be taken."""
    code = body.get("code")
    if not isinstance(code, str) or not CODE_RE.match(code.strip().upper()):
        raise CurrencyError("bad_currency", "the code is three letters A-Z")
    code = code.strip().upper()
    if code == LOCAL:
        raise CurrencyError("bad_currency", "LOCAL is not a currency code")
    decimals = body.get("decimals")
    if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 3:
        raise CurrencyError("bad_currency", "decimals are a whole number from 0 to 3")
    if code == USD:
        decimals = 2  # USD is kept in cents, whatever was sent
    sub_en = _text(body, "subunit_en", MAX_NAME, required=False)
    sub_ar = _text(body, "subunit_ar", MAX_NAME, required=False)
    return Currency(
        code=code,
        name_en=_text(body, "name_en", MAX_NAME) or code,
        name_ar=_text(body, "name_ar", MAX_NAME) or code,
        symbol_en=_text(body, "symbol_en", MAX_SYMBOL) or code,
        symbol_ar=_text(body, "symbol_ar", MAX_SYMBOL) or code,
        decimals=decimals,
        subunit_en=sub_en if decimals else None,
        subunit_ar=sub_ar if decimals else None,
    )


def _store(db: Session, ctx: AuditContext, key: str, old: Any, value: Any, reason: str) -> None:
    now = utcnow()
    db.add(AppSetting(key=key, value=value, effective_from=now, reason=reason,
                      created_by=ctx.user_id))
    db.flush()
    audit.record(db, ctx, "set_setting", "app_setting", key, {"value": old},
                 {"value": value, "effective_from": now})


def set_currency(db: Session, ctx: AuditContext, body: dict[str, Any]) -> Currency:
    """PUT /api/settings/local_currency. Changing the code or the decimals is refused once the
    currency is in use (CurrencyError "currency_in_use" with the count). A new code drops the
    stored rates (the seed's Bahraini dinar peg included), which are the old currency's."""
    new = validate(body)
    old = current(db)
    if new == old:
        return old
    if (new.code, new.decimals) != (old.code, old.decimals):
        count = in_use_count(db)
        if count:
            raise CurrencyError("currency_in_use", "amounts are stored in the local currency",
                                count=count)
    if new.code != old.code:  # the old currency's rates (the seed's peg too) aren't this one's
        for row in db.scalars(select(FxRate).where(FxRate.base == LOCAL)):
            audit.record(db, ctx, "delete", "fx_rate", row.id, audit.snapshot(row), None)
            db.delete(row)
        db.flush()
    _store(db, ctx, KEY, old.fields(), new.fields(), "set in Settings")
    return new


def set_rate(db: Session, ctx: AuditContext, usd: Any, at: datetime | None = None,
             applies_from: date | None = None) -> FxRate:
    """PUT /api/settings/local_currency/rate: USD for one unit, from now or from the start of
    business day `applies_from` (an older rate entered late, so past amounts in the local
    currency find it)."""
    from app.services import catalog  # catalog imports settings services

    if current(db).is_usd:
        raise CurrencyError("bad_currency", "US dollars need no rate")
    try:
        value = Decimal(str(usd))
    except (InvalidOperation, ValueError) as exc:
        raise CurrencyError("bad_currency", "the rate is a number") from exc
    if not value.is_finite() or value <= 0 or value >= MAX_RATE:
        raise CurrencyError("bad_currency", "the rate is more than zero")
    value = value.quantize(Decimal("1e-18"))
    if value <= 0:
        raise CurrencyError("bad_currency", "the rate is more than zero")
    now = utcnow()
    if applies_from is not None:
        from app.core.timeutil import accounting_day_bounds
        from app.services import settings as cfg_service

        config = cfg_service.accounting_config(db, now)
        at = accounting_day_bounds(applies_from, config.timezone, config.day_start_hour)[0]
        if at > now:
            raise CurrencyError("bad_currency", "the rate can't apply from a future day")
        if db.scalar(select(FxRate.id).where(FxRate.base == LOCAL, FxRate.quote == USD,
                                             FxRate.as_of == at)) is not None:
            raise CurrencyError("bad_currency", "a rate already starts on that day")
    return catalog.create_fx_rate(db, ctx, base=LOCAL, quote=USD, rate=value,
                                  as_of=at or now, source=MANUAL_SOURCE)


def delete_rate(db: Session, ctx: AuditContext, rate_id: int) -> date:
    """DELETE /api/settings/local_currency/rate/{id}: a rate entered by mistake (or the seed's
    peg) goes. Refused ("rate_in_use") while a stored amount names it. Answers the business day
    from which figures must be worked out again."""
    from app.services import accounting  # imports this module

    row = db.get(FxRate, rate_id)
    if row is None or row.base != LOCAL:
        raise CurrencyError("rate_not_found")
    if db.scalar(select(func.count()).select_from(RevenueRecord).where(
            RevenueRecord.fx_rate_id == row.id)):
        raise CurrencyError("rate_in_use", "a stored amount was turned into USD with it")
    first = earliest_row(db)
    # The first rate also stood for every day before it.
    day = accounting.business_day(db, row.as_of)
    if first is not None and first.id == row.id:
        day = min(day, db.scalar(select(func.min(DailyDevicePnl.day))) or day)
    audit.record(db, ctx, "delete", "fx_rate", row.id, audit.snapshot(row), None)
    db.delete(row)
    db.flush()
    return day


def set_auto_rate(db: Session, ctx: AuditContext, value: bool) -> bool:
    old = auto_rate_on(db)
    if old != value:
        _store(db, ctx, AUTO_KEY, old, value, "set in Settings")
    return value


# ---------------------------------------------------------------- the daily rate


def _last_auto(db: Session) -> datetime | None:
    return db.scalar(select(func.max(FxRate.as_of)).where(
        FxRate.base == LOCAL, FxRate.quote == USD, FxRate.source == AUTO_SOURCE))


def fetch_rate(http: httpx.Client, code: str, sleep: Any = None) -> Decimal:
    """USD for one `code` from open.er-api.com (free, no key). IntegrationError or ValueError when
    the answer is not a usable rate."""
    from app.integrations.base import IntegrationError, request_json

    status, data = request_json(http, "GET", AUTO_URL, sleep=sleep or (lambda _s: None),
                                delays=())
    if status != 200 or not isinstance(data, dict) or data.get("result") != "success":
        raise IntegrationError("bad_response", f"open.er-api: HTTP {status}")
    per_usd = (data.get("rates") or {}).get(code)
    if isinstance(per_usd, bool) or not isinstance(per_usd, int | float | str):
        raise IntegrationError("bad_response", f"open.er-api has no rate for {code}")
    units = Decimal(str(per_usd))
    if not units.is_finite() or units <= 0:
        raise IntegrationError("bad_response", f"open.er-api gave {code} a bad rate")
    return (Decimal(1) / units).quantize(Decimal("1e-18"))


def auto_rate(db: Session, http: httpx.Client, now: datetime | None = None,
              sleep: Any = None, force: bool = False) -> dict[str, Any] | None:
    """The sync pass's step: when the automatic rate is on, store today's rate at most once a
    day. Never raises: a failure is logged, answered, and the last rate stays."""
    now = now or utcnow()
    try:
        if not auto_rate_on(db):
            return None
        cur = current(db)
        if cur.is_usd:
            return None
        last = _last_auto(db)
        if not force and last is not None and now - last < AUTO_EVERY:
            return {"skipped": "read less than a day ago"}
        rate = fetch_rate(http, cur.code, sleep)
        with db.begin_nested():  # a refused row leaves the pass's session usable
            db.add(FxRate(base=LOCAL, quote=USD, rate=rate, as_of=now, source=AUTO_SOURCE))
        return {"code": cur.code, "usd_per_unit": str(rate)}
    except Exception as exc:  # noqa: BLE001 - the rate must never stop the pass
        log.warning("the local currency's rate could not be read: %s", type(exc).__name__)
        return {"error": f"{type(exc).__name__}: {exc}"}
