"""Platform accounts, device links, sync status, rentals, mining, telemetry, alerts, CSV import."""

from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api import agent_files
from app.api.dashboard import _json
from app.api.deps import AppSettings, AuditCtx, CurrentPrincipal, Principal, client_ip, require
from app.core.config import Settings
from app.core.security import (
    Permission,
    hash_password,
    validate_password_strength,
    verify_password,
)
from app.core.timeutil import utcnow
from app.db.session import DbSession
from app.integrations import kryptex as kryptex_api
from app.integrations.base import make_client
from app.models import (
    Alert,
    AlertRule,
    Device,
    DeviceGpu,
    DevicePlatformLink,
    DeviceStatusSnapshot,
    GpuModel,
    IntegrationAccount,
    Payout,
    Platform,
    PlatformSnapshot,
    Rental,
    RevenueRecord,
    SyncRun,
    TelemetryReading,
)
from app.models.common import (
    AlertKind,
    AlertSeverity,
    DeviceType,
    IntegrationStatus,
    MiningRecognition,
    OperatingState,
    PlatformRole,
    PricePeriodDb,
    RentalEvidence,
    RentalStatus,
    RentalType,
    RevenueNature,
    RevenueSource,
    RevenueStream,
    SyncStatus,
    TelemetrySource,
)
from app.services import (
    accounting,
    alerts,
    asic,
    audit,
    card_machines,
    cards,
    distribution,
    earnings,
    enrolment,
    imports,
    machines,
    mining_address,
    project,
    rental_tab,
    salad,
    sync,
)
from app.services import auth as auth_service
from app.services import devices as device_service
from app.services import settings as cfg_service
from app.services.audit import AuditContext
from app.services.dashboard import STALE_AFTER

router = APIRouter(prefix="/api", tags=["integrations"])
Viewer = Annotated[Principal, Depends(require(Permission.VIEW))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_OPERATIONS))]
Admin = Annotated[Principal, Depends(require(Permission.ADMIN))]


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=detail)


def _bad(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _platform_codes(db) -> dict[int, str]:  # noqa: ANN001
    return dict(db.execute(select(Platform.id, Platform.code)).all())


def _account_out(db, a: IntegrationAccount, codes: dict[int, str]) -> dict[str, Any]:  # noqa: ANN001
    """Never includes credentials. The address is public-by-design wallet data."""
    last = db.scalars(
        select(SyncRun)
        .where(SyncRun.integration_account_id == a.id)
        .order_by(desc(SyncRun.started_at), desc(SyncRun.id))
        .limit(1)
    ).first()
    return {
        "id": a.id,
        "platform": codes[a.platform_id],
        "label": a.label,
        "is_enabled": a.is_enabled,
        "status": a.status.value,
        "coin": a.config.get("coin"),
        "address": a.config.get("address"),
        "backoff_until": a.config.get("backoff_until"),
        "last_success_at": a.last_success_at,
        "last_error_at": a.last_error_at,
        "last_error": a.last_error,
        "last_run": None
        if last is None
        else {
            "status": last.status.value,
            "started_at": last.started_at,
            "finished_at": last.finished_at,
            "fetched": last.records_fetched,
            "inserted": last.records_inserted,
            "updated": last.records_updated,
            "skipped": last.records_skipped,
            "error": last.error,
        },
    }


@router.get("/sync/status")
def sync_status(_: Viewer, db: DbSession, settings: AppSettings) -> dict[str, Any]:
    last = db.scalar(
        select(func.max(SyncRun.finished_at)).where(SyncRun.status == SyncStatus.SUCCESS)
    )
    failing = db.scalar(
        select(func.count())
        .select_from(IntegrationAccount)
        .where(IntegrationAccount.is_enabled.is_(True), IntegrationAccount.last_error.is_not(None))
    )
    accounts = db.scalar(
        select(func.count())
        .select_from(IntegrationAccount)
        .where(IntegrationAccount.is_enabled.is_(True))
    )
    return _json(
        {
            "last_success_at": last,
            "failing": failing,
            "accounts": accounts,
            "clore_key_set": bool(
                settings.clore_api_key and settings.clore_api_key.get_secret_value()
            ),
        }
    )


USED_DAYS = 14  # an account that brought nothing in this long, linked to nothing, isn't in use


def _account_use(db, a: IntegrationAccount, code: str) -> dict[str, Any]:  # noqa: ANN001
    """Which side of the panel an account serves, from the machines it is linked to (Clore rents
    graphics cards), and whether it is in use: linked to a working machine, or it brought something
    in the last two weeks (the owner, 2026-12-13: «يخبرني الي استعمله والي ما استعمله»)."""
    today = utcnow().date()
    linked = db.execute(
        select(Device.id, Device.name, Device.device_type)
        .join(DevicePlatformLink, DevicePlatformLink.device_id == Device.id)
        .where(DevicePlatformLink.integration_account_id == a.id, Device.archived_at.is_(None),
               or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today))
        .distinct()
    ).all()
    kinds = {"asic" if t is DeviceType.ASIC else "gpu" for _id, _name, t in linked}
    last_income = db.scalar(select(func.max(RevenueRecord.period_end)).where(
        RevenueRecord.integration_account_id == a.id))
    if not kinds and last_income is not None:
        kinds = {"asic" if t is DeviceType.ASIC else "gpu" for (t,) in db.execute(
            select(Device.device_type).join(RevenueRecord, RevenueRecord.device_id == Device.id)
            .where(RevenueRecord.integration_account_id == a.id).distinct())}
    if code == "clore":
        kinds.add("gpu")
    recent = last_income is not None and last_income >= utcnow() - timedelta(days=USED_DAYS)
    why = "linked" if linked else "income" if recent else "none"
    return {
        "sides": sorted(kinds),
        "used": why != "none",
        "used_why": why,
        "machines": [name for _id, name, _t in linked],
        "last_income_at": last_income,
    }


@router.get("/integrations")
def list_accounts(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    codes = _platform_codes(db)
    rows = db.scalars(select(IntegrationAccount).order_by(IntegrationAccount.id))
    return _json([{**_account_out(db, a, codes), **_account_use(db, a, codes[a.platform_id])}
                  for a in rows if not a.config.get("removed_at")
                  and codes[a.platform_id] != salad.CODE])  # Salad has its own page


class RemoveIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)


@router.post("/integrations/remove")
def remove_accounts(body: RemoveIn, _: Admin, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """The accounts chosen to go. One that never brought anything is deleted; one with history is
    taken off the list and no longer read, its past staying in the books as it was."""
    deleted, hidden = [], []
    for account_id in sorted(set(body.ids)):
        a = db.get(IntegrationAccount, account_id)
        if a is None or a.config.get("removed_at"):
            continue
        history = any(db.scalar(select(func.count()).select_from(model).where(
            model.integration_account_id == a.id)) for model in (RevenueRecord, Rental, Payout))
        before = {"label": a.label, "is_enabled": a.is_enabled}
        if history:
            a.config = {**a.config, "removed_at": utcnow().isoformat()}
            a.is_enabled = False
            audit.record(db, ctx, "update", "integration_account", a.id, before,
                         {"removed": True, "is_enabled": False})
            hidden.append(a.id)
        else:
            audit.record(db, ctx, "delete", "integration_account", a.id, before, None)
            db.delete(a)
            deleted.append(account_id)
    db.commit()
    return {"deleted": deleted, "hidden": hidden}


class KryptexIn(BaseModel):
    coin: str = Field(pattern=r"^[a-z0-9-]{2,24}$")
    address: str = Field(min_length=3, max_length=200, pattern=r"^[^\s/?#]+$")
    price_id: str | None = Field(default=None, pattern=r"^[a-z0-9-]{2,64}$")
    hashrate_unit: str | None = Field(default=None, max_length=16)


def _check_coin(coin: str) -> None:
    """Refuses a coin Kryptex runs no pool for (a name typed with a suffix, as "prl-mine" on
    2026-12-02, made every read fail with HTTP 502). One call; when Kryptex can't be asked, the
    coin is taken as given."""
    with make_client() as http:
        if kryptex_api.pool_exists(http, coin) is False:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="kryptex_no_pool")


@router.post("/integrations/kryptex", status_code=status.HTTP_201_CREATED)
def add_kryptex(body: KryptexIn, _: Admin, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    platform_id = imports.platform_id_for(db, "kryptex")
    label = f"{body.coin.upper()} {body.address[:10]}"
    if db.scalar(
        select(IntegrationAccount.id).where(
            IntegrationAccount.platform_id == platform_id, IntegrationAccount.label == label
        )
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="this coin and address already exist")
    _check_coin(body.coin)
    account = IntegrationAccount(
        platform_id=platform_id, label=label, config=body.model_dump(exclude_none=True)
    )
    db.add(account)
    db.flush()
    audit.record(db, ctx, "create", "integration_account", account.id, None, {"label": label})
    db.commit()
    return _json(_account_out(db, account, _platform_codes(db)))


class AddressIn(BaseModel):
    coin: str = Field(pattern=r"^[a-z0-9-]{2,24}$")
    address: str = Field(min_length=3, max_length=200, pattern=r"^[^\s/?#]+$")
    worker: str = Field(min_length=1, max_length=255, pattern=r"^[^\s/?#]+$")
    from_day: date


@router.post("/devices/{device_id}/mining-address")
def change_mining_address(
    device_id: int, body: AddressIn, _: Admin, db: DbSession, ctx: AuditCtx,
    settings: AppSettings,
) -> dict[str, Any]:
    """The machine mines to a new address from `from_day`. The new address is read once now so
    its figures show straight away; the old one stays tracked until it is paid out."""
    device = db.get(Device, device_id)
    if device is None or device.archived_at is not None:
        raise _not_found("device_not_found")
    try:
        account = mining_address.change_address(
            db, ctx, device, body.coin, body.address, body.worker, body.from_day)
    except mining_address.AddressError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    run = sync.run_one(db, settings, account)
    db.commit()
    distribution.refresh_from(db, ctx, body.from_day)
    db.commit()
    return _json({"account_id": account.id, "label": account.label,
                  "read": run.status.value, "error": run.error})


class EnabledIn(BaseModel):
    is_enabled: bool


@router.patch("/integrations/{account_id}")
def set_enabled(
    account_id: int, body: EnabledIn, _: Admin, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    account = db.get(IntegrationAccount, account_id)
    if account is None:
        raise _not_found("account_not_found")
    audit.record(
        db,
        ctx,
        "update",
        "integration_account",
        account.id,
        {"is_enabled": account.is_enabled},
        {"is_enabled": body.is_enabled},
    )
    account.is_enabled = body.is_enabled
    db.commit()
    return _json(_account_out(db, account, _platform_codes(db)))


class CoinIn(BaseModel):
    coin: str = Field(pattern=r"^[a-z0-9-]{2,24}$")


@router.post("/integrations/{account_id}/coin")
def change_coin(account_id: int, body: CoinIn, _: Admin, db: DbSession,
                ctx: AuditCtx) -> dict[str, Any]:
    """Corrects a Kryptex account's coin (typed wrong when it was added), keeping its address and
    what it has read. Its error is cleared and it is read again at the next pass."""
    account = db.get(IntegrationAccount, account_id)
    if account is None:
        raise _not_found("account_not_found")
    if _platform_codes(db)[account.platform_id] != "kryptex":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_a_kryptex_account")
    address = str(account.config.get("address", ""))
    label = f"{body.coin.upper()} {address[:10]}"
    if db.scalar(select(IntegrationAccount.id).where(
            IntegrationAccount.platform_id == account.platform_id,
            IntegrationAccount.label == label, IntegrationAccount.id != account.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="this coin and address already exist")
    _check_coin(body.coin)
    before = {"coin": account.config.get("coin"), "label": account.label}
    account.config = {k: v for k, v in account.config.items() if k != "backoff_until"} | {
        "coin": body.coin}
    account.label = label
    # As a new account: nothing read under this coin yet.
    account.status, account.last_error = IntegrationStatus.NOT_CONFIGURED, None
    audit.record(db, ctx, "update", "integration_account", account.id, before,
                 {"coin": body.coin, "label": label})
    db.commit()
    return _json(_account_out(db, account, _platform_codes(db)))


@router.post("/sync/run")
def run_sync(_: Admin, db: DbSession, settings: AppSettings, ctx: AuditCtx) -> dict[str, Any]:
    """A manual pass. Skips an account still backing off after a refusal, so repeated clicks can't
    get the address banned."""
    summary = sync.run_pass(db, settings, ctx=ctx)
    return _json({k: summary[k] for k in ("at", "accounts", "prices", "alerts")})


@router.get("/integrations/externals")
def externals(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    """Servers and workers the platforms reported, with what each is linked to."""
    latest = (
        db.execute(
            select(
                DeviceStatusSnapshot.integration_account_id,
                DeviceStatusSnapshot.external_id,
                func.max(DeviceStatusSnapshot.captured_at),
            ).group_by(
                DeviceStatusSnapshot.integration_account_id, DeviceStatusSnapshot.external_id
            )
        )
        .all()
    )
    today = accounting.business_today(db)
    out = []
    for account_id, external_id, seen in latest:
        link = db.scalars(
            select(DevicePlatformLink).where(
                DevicePlatformLink.integration_account_id == account_id,
                DevicePlatformLink.external_id == external_id,
                or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
            )
        ).first()
        out.append(
            {
                "integration_account_id": account_id,
                "external_id": external_id,
                "last_seen_at": seen,
                "link_id": link.id if link else None,
                "device_id": link.device_id if link else None,
            }
        )
    return _json(out)


class LinkIn(BaseModel):
    device_id: int
    integration_account_id: int
    role: PlatformRole
    external_id: str = Field(min_length=1, max_length=255)
    active_from: date


@router.get("/integrations/links")
def list_links(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    rows = db.scalars(select(DevicePlatformLink).order_by(DevicePlatformLink.id))
    return _json(
        [
            {
                "id": x.id,
                "device_id": x.device_id,
                "role": x.role.value,
                "integration_account_id": x.integration_account_id,
                "external_id": x.external_id,
                "active_from": x.active_from,
                "active_to": x.active_to,
            }
            for x in rows
        ]
    )


@router.post("/integrations/links", status_code=status.HTTP_201_CREATED)
def add_link(body: LinkIn, _: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    if db.get(Device, body.device_id) is None:
        raise _not_found("device_not_found")
    if db.get(IntegrationAccount, body.integration_account_id) is None:
        raise _not_found("account_not_found")
    overlap = db.scalar(
        select(DevicePlatformLink.id).where(
            DevicePlatformLink.integration_account_id == body.integration_account_id,
            DevicePlatformLink.external_id == body.external_id,
            DevicePlatformLink.role == body.role,
            or_(
                DevicePlatformLink.active_to.is_(None),
                DevicePlatformLink.active_to >= body.active_from,
            ),
        )
    )
    if overlap:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="this external id is already linked")
    link = DevicePlatformLink(**body.model_dump())
    db.add(link)
    db.flush()
    attached = sync.backfill_links(db, link)
    db.flush()
    distribution.refresh_from(db, ctx, link.active_from)
    audit.record(
        db,
        ctx,
        "create",
        "device_platform_link",
        link.id,
        None,
        {"device_id": link.device_id, "external_id": link.external_id},
    )
    db.commit()
    return _json({"id": link.id, "attached_records": attached})


class LinkEndIn(BaseModel):
    active_to: date


@router.post("/integrations/links/{link_id}/end")
def end_link(
    link_id: int, body: LinkEndIn, _: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    link = db.get(DevicePlatformLink, link_id)
    if link is None:
        raise _not_found("link_not_found")
    if body.active_to < link.active_from:
        raise _bad("end date is before the link started")
    audit.record(
        db,
        ctx,
        "update",
        "device_platform_link",
        link.id,
        {"active_to": link.active_to},
        {"active_to": body.active_to},
    )
    link.active_to = body.active_to
    db.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------- rentals


def _rental_out(  # noqa: ANN001
    db, r: Rental, codes: dict[int, str], names: dict[int, str], received: dict[int, Decimal]
) -> dict[str, Any]:
    sums = (
        db.execute(
            select(RevenueRecord.nature, func.sum(RevenueRecord.usd_net_amount))
            .where(RevenueRecord.rental_id == r.id, RevenueRecord.superseded_by_id.is_(None))
            .group_by(RevenueRecord.nature)
        )
        .all()
    )
    usd = {k.value: v for k, v in sums}
    return {
        "id": r.id,
        "platform": codes[r.platform_id],
        "device_id": r.device_id,
        "device_name": names.get(r.device_id),
        "external_server_id": r.external_server_id,
        "started_at": r.started_at,
        "ended_at": r.ended_at,
        "expected_end_at": r.expected_end_at,
        "status": r.status.value,
        "rental_type": r.rental_type.value,
        "evidence": r.evidence.value,
        "currency": r.currency,
        "price": r.price,
        "price_period": r.price_period.value if r.price_period else None,
        "gpu_count": r.gpu_count,
        "money": {
            **project.rental_money(db, r),
            **(project.rental_received(db, r) if r.status is RentalStatus.ACTIVE else {}),
        },
        "actual_usd": usd.get("actual"),
        "estimate_usd": usd.get("estimate"),
        # What reached the wallet in the rental's window, net of Clore's fee (rental_tab).
        "received_usd": received.get(r.id),
        "notes": r.notes,
    }


@router.get("/rentals")
def list_rentals(
    _: Viewer,
    db: DbSession,
    device_id: int | None = None,
    limit: Annotated[int, Field(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    query = select(Rental).order_by(desc(Rental.started_at)).limit(limit)
    if device_id:
        query = query.where(Rental.device_id == device_id)
    codes = _platform_codes(db)
    names = dict(db.execute(select(Device.id, Device.name)).all())
    account = db.scalars(
        select(PlatformSnapshot)
        .where(PlatformSnapshot.endpoint == "wallets")
        .order_by(desc(PlatformSnapshot.captured_at))
        .limit(1)
    ).first()
    wallets = []
    if account and isinstance(account.payload, dict):
        wallets = [
            {"name": w.get("name"), "balance": str(w.get("balance"))}
            for w in account.payload.get("wallets") or []
            if isinstance(w, dict)
        ]
    rentals = list(db.scalars(query))
    received = rental_tab.received_by_rental(db, rentals, utcnow())
    return _json(
        {
            "rentals": [_rental_out(db, r, codes, names, received) for r in rentals],
            "wallets": wallets,
            "wallets_at": account.captured_at if account else None,
        }
    )


class RentalIn(BaseModel):
    device_id: int
    started_at: datetime
    ended_at: datetime | None = None
    rental_type: RentalType = RentalType.UNKNOWN
    currency: str | None = Field(default=None, max_length=32)
    price: Decimal | None = Field(default=None, ge=0)
    price_period: PricePeriodDb | None = None
    gpu_count: int | None = Field(default=None, gt=0)
    reference: str | None = Field(default=None, max_length=128)
    revenue_usd: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None


@router.post("/rentals", status_code=status.HTTP_201_CREATED)
def add_rental(body: RentalIn, principal: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """A rental entered by hand. Entering the same device + start + reference again is refused."""
    if db.get(Device, body.device_id) is None:
        raise _not_found("device_not_found")
    if body.started_at.tzinfo is None or (body.ended_at and body.ended_at.tzinfo is None):
        raise _bad("times need a timezone")
    if body.ended_at and body.ended_at < body.started_at:
        raise _bad("the end is before the start")
    if body.ended_at and body.ended_at > utcnow():
        raise _bad("the end is in the future")
    if (body.price is None) != (body.price_period is None):
        raise _bad("a price needs its period (hour or day)")
    if body.revenue_usd is not None and body.ended_at is None:
        raise _bad("actual revenue needs an end time")
    platform_id = imports.platform_id_for(db, "manual")
    source_id = f"manual:{body.device_id}:{body.started_at.isoformat()}:{body.reference or ''}"
    rental = Rental(
        platform_id=platform_id,
        source_record_id=source_id,
        device_id=body.device_id,
        started_at=body.started_at,
        ended_at=body.ended_at,
        rental_type=body.rental_type,
        status=RentalStatus.COMPLETED if body.ended_at else RentalStatus.ACTIVE,
        evidence=RentalEvidence.MANUAL,
        currency=body.currency,
        price=body.price,
        price_period=body.price_period,
        gpu_count=body.gpu_count,
        notes=body.notes,
    )
    db.add(rental)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="this rental already exists") from exc
    if body.revenue_usd is not None:
        db.add(
            RevenueRecord(
                platform_id=platform_id,
                source_record_id=f"{source_id}:revenue",
                device_id=body.device_id,
                rental_id=rental.id,
                stream=RevenueStream.RENTAL,
                nature=RevenueNature.ACTUAL,
                source=RevenueSource.MANUAL_ADJUSTMENT,
                period_start=body.started_at,
                period_end=body.ended_at,
                currency="USD",
                gross_amount=body.revenue_usd,
                net_amount=body.revenue_usd,
                usd_net_amount=body.revenue_usd,
                created_by=principal.user.id,
            )
        )
    audit.record(db, ctx, "create", "rental", rental.id, None, {"device_id": body.device_id})
    db.flush()
    distribution.refresh_from(db, ctx, body.started_at.date())
    db.commit()
    return _json({"id": rental.id})


class RentalEndIn(BaseModel):
    ended_at: datetime


@router.post("/rentals/{rental_id}/end")
def end_rental(
    rental_id: int, body: RentalEndIn, _: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    rental = db.get(Rental, rental_id)
    if rental is None:
        raise _not_found("rental_not_found")
    if rental.evidence is not RentalEvidence.MANUAL:
        raise _bad("only rentals entered by hand can be ended by hand")
    if rental.status is not RentalStatus.ACTIVE:
        raise _bad("this rental has already ended")
    if (
        body.ended_at.tzinfo is None
        or body.ended_at < rental.started_at
        or body.ended_at > utcnow()
    ):
        raise _bad("the end must be between the start and now, with a timezone")
    audit.record(
        db, ctx, "update", "rental", rental.id, {"ended_at": None}, {"ended_at": body.ended_at}
    )
    rental.ended_at, rental.status = body.ended_at, RentalStatus.COMPLETED
    db.commit()
    return {"status": "ok"}


class CsvMapping(BaseModel):
    date: str
    amount: str
    currency: str | None = None
    default_currency: str | None = None
    fee: str | None = None
    end_date: str | None = None
    record_id: str | None = None


class CsvIn(BaseModel):
    csv_text: str = Field(max_length=5_000_000)
    device_id: int
    stream: RevenueStream = RevenueStream.RENTAL
    platform: Literal["clore", "kryptex", "manual"] = "clore"
    mapping: CsvMapping


@router.post("/imports/revenue/columns")
def csv_columns(body: dict[str, str], _: Editor) -> dict[str, Any]:
    return {"columns": imports.columns(body.get("csv_text", ""))}


def _parse(db, body: CsvIn) -> tuple[imports.Parsed, int]:  # noqa: ANN001
    if db.get(Device, body.device_id) is None:
        raise _not_found("device_not_found")
    platform_id = imports.platform_id_for(db, body.platform)
    try:
        return imports.parse(
            db,
            body.csv_text,
            imports.Mapping(**body.mapping.model_dump()),
            platform_id,
            body.device_id,
        ), platform_id
    except imports.ImportError_ as exc:
        raise _bad(str(exc)) from exc


@router.post("/imports/revenue/preview")
def csv_preview(body: CsvIn, _: Editor, db: DbSession) -> dict[str, Any]:
    parsed, _p = _parse(db, body)
    totals: dict[str, Decimal] = {}
    for row in parsed.rows:
        totals[row["currency"]] = (
            totals.get(row["currency"], Decimal(0)) + row["gross"] - row["fee"]
        )
    return _json(
        {
            "new_rows": len(parsed.rows),
            "duplicates": parsed.duplicates,
            "errors": parsed.errors[:50],
            "error_count": len(parsed.errors),
            "net_by_currency": totals,
        }
    )


@router.post("/imports/revenue/commit")
def csv_commit(body: CsvIn, principal: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    parsed, platform_id = _parse(db, body)
    if parsed.errors:
        raise _bad(f"{len(parsed.errors)} rows can't be read; nothing was imported")
    result = imports.commit(db, parsed, platform_id, body.device_id, body.stream, principal.user.id)
    audit.record(
        db, ctx, "create", "csv_import", None, None, {**result, "device_id": body.device_id}
    )
    db.flush()
    if parsed.rows:
        distribution.refresh_from(db, ctx, min(r["start"] for r in parsed.rows).date())
    db.commit()
    return result


# ---------------------------------------------------------------- mining


@router.get("/mining/earnings")
def mining_earnings(_: Viewer, db: DbSession) -> dict[str, Any]:
    """What each mining machine earns a day, with the two checks beside it."""
    return _json({"devices": earnings.summary(db, utcnow())})


@router.get("/mining/summary")
def mining_summary(_: Viewer, db: DbSession) -> dict[str, Any]:
    platform_id = imports.platform_id_for(db, "kryptex")
    out = []
    for a in db.scalars(
        select(IntegrationAccount)
        .where(
            IntegrationAccount.platform_id == platform_id, IntegrationAccount.is_enabled.is_(True)
        )
        .order_by(IntegrationAccount.id)
    ):
        balance = db.scalars(
            select(PlatformSnapshot)
            .where(
                PlatformSnapshot.integration_account_id == a.id,
                PlatformSnapshot.endpoint == "balance",
            )
            .order_by(desc(PlatformSnapshot.captured_at))
            .limit(1)
        ).first()
        latest = db.scalar(
            select(func.max(DeviceStatusSnapshot.captured_at)).where(
                DeviceStatusSnapshot.integration_account_id == a.id
            )
        )
        workers = (
            db.scalars(
                select(DeviceStatusSnapshot).where(
                    DeviceStatusSnapshot.integration_account_id == a.id,
                    DeviceStatusSnapshot.captured_at == latest,
                )
            ).all()
            if latest
            else []
        )
        payouts = db.scalars(
            select(Payout)
            .where(Payout.integration_account_id == a.id)
            .order_by(desc(Payout.paid_at))
            .limit(50)
        ).all()
        rewards = db.scalars(
            select(RevenueRecord)
            .where(
                RevenueRecord.integration_account_id == a.id,
                RevenueRecord.source == RevenueSource.PLATFORM_REPORTED,
            )
            .order_by(desc(RevenueRecord.period_start))
            .limit(31)
        ).all()
        raw = db.scalars(
            select(PlatformSnapshot)
            .where(
                PlatformSnapshot.integration_account_id == a.id,
                PlatformSnapshot.endpoint == "workers",
            )
            .order_by(desc(PlatformSnapshot.captured_at))
            .limit(1)
        ).first()
        details = {
            w.get("worker"): w
            for w in (raw.payload if raw and isinstance(raw.payload, list) else [])
            if isinstance(w, dict)
        }
        code = str(a.config.get("coin", "")).upper()
        today_start = accounting.make_day_context(db, accounting.business_today(db)).start
        earned = db.execute(
            select(
                func.coalesce(func.sum(RevenueRecord.net_amount), 0),
                func.coalesce(func.sum(RevenueRecord.usd_net_amount), 0),
            ).where(
                RevenueRecord.integration_account_id == a.id,
                RevenueRecord.nature == RevenueNature.ESTIMATE,
                RevenueRecord.period_end >= today_start,
            )
        ).one()
        linked = db.execute(
            select(Device.id, Device.device_type)
            .join(DevicePlatformLink, DevicePlatformLink.device_id == Device.id)
            .where(DevicePlatformLink.integration_account_id == a.id)
        ).all()
        names = dict(db.execute(select(Device.id, Device.name)).all())
        wanted = dict(db.execute(select(Device.id, Device.mining_wanted)).all())
        payload = balance.payload if balance and isinstance(balance.payload, dict) else {}
        total = payload.get("total")
        if a.config.get("replaced_by") and not total and not any(
            w.device_id for w in workers
        ):  # an old address nothing mines to any more, and paid out: nothing left to follow
            continue
        worth = cfg_service.to_usd(db, Decimal(str(total)), code, utcnow()) if total else None
        out.append(
            {
                "id": a.id,
                "label": a.label,
                "side": "asic" if any(t is DeviceType.ASIC for _i, t in linked) else "gpu",
                "device_ids": sorted({i for i, _t in linked}),
                "address": a.config.get("address"),
                "coin": code,
                "status": a.status.value,
                "last_error": a.last_error,
                "last_success_at": a.last_success_at,
                "balance": balance.payload if balance else None,
                "balance_usd": worth[0] if worth else None,
                "earned_today": earned[0],
                "earned_today_usd": earned[1],
                "balance_at": balance.captured_at if balance else None,
                "workers": [
                    {
                        "name": w.external_id,
                        "state": w.state.value,
                        "hashrate": w.hashrate,
                        "unit": w.hashrate_unit,
                        "device_id": w.device_id,
                        "device_name": names.get(w.device_id),
                        "mining_wanted": wanted.get(w.device_id),
                        "running_seconds": _running_seconds(db, w),
                        **_worker_details(details.get(w.external_id, {})),
                    }
                    for w in workers
                ],
                "payouts": [
                    {
                        "id": p.id,
                        "paid_at": p.paid_at,
                        "amount": p.amount,
                        "coin": p.coin,
                        "txid": p.txid,
                        "status": p.status,
                        "usd": p.usd_amount,
                    }
                    for p in payouts
                ],
                "rewards": [
                    {
                        "day": r.period_start.date(),
                        "amount": r.net_amount,
                        "usd": r.usd_net_amount,
                        "device_id": r.device_id,
                    }
                    for r in rewards
                ],
            }
        )
    return _json({"accounts": out})


def _running_seconds(db, latest: DeviceStatusSnapshot) -> int | None:  # noqa: ANN001
    """How long a worker has been mining without a break. The pool doesn't report this, so it comes
    from the panel's own readings: back to the first one of the unbroken run, or to a silence too
    long to say what happened in it."""
    if latest.state is not OperatingState.RUNNING:
        return None
    start = latest.captured_at
    for snap in db.scalars(
        select(DeviceStatusSnapshot)
        .where(
            DeviceStatusSnapshot.integration_account_id == latest.integration_account_id,
            DeviceStatusSnapshot.external_id == latest.external_id,
            DeviceStatusSnapshot.captured_at < start,
        )
        .order_by(desc(DeviceStatusSnapshot.captured_at))
    ):
        if snap.state is not OperatingState.RUNNING:
            break
        if start - snap.captured_at > accounting.SNAPSHOT_MAX_GAP:
            break
        start = snap.captured_at
    return int((utcnow() - start).total_seconds())


def _worker_details(raw: dict[str, Any]) -> dict[str, Any]:
    """What the pool said about a worker beyond its state, as the pool said it."""
    return {
        "connected": raw.get("status") == "online" if raw else None,
        "hashrate_24h": raw.get("avg_hashrate_24h"),
        "valid": raw.get("valid"),
        "stale": raw.get("stale"),
        "invalid": raw.get("invalid"),
        "last_share": kryptex_api.parse_time(raw.get("last_share")),
        "software": raw.get("agent") or None,
    }


class ManualIncomeIn(BaseModel):
    device_id: int
    day: date
    amount: Decimal = Field(gt=0, max_digits=28, decimal_places=18)
    currency: Literal["USD", "BHD", "BCH", "BSV"]
    note: str | None = Field(default=None, max_length=500)


def _manual_rows(db, device_id: int | None = None) -> list[dict[str, Any]]:  # noqa: ANN001
    query = select(RevenueRecord).where(
        RevenueRecord.stream == RevenueStream.MINING,
        RevenueRecord.source == RevenueSource.MANUAL_ADJUSTMENT,
    )
    if device_id:
        query = query.where(RevenueRecord.device_id == device_id)
    names = dict(db.execute(select(Device.id, Device.name)).all())
    return [
        {
            "id": r.id,
            "device_id": r.device_id,
            "device_name": names.get(r.device_id),
            "day": r.period_start.date(),
            "amount": r.net_amount,
            "currency": r.currency,
            "usd": r.usd_net_amount,
            "note": r.notes,
        }
        for r in db.scalars(query.order_by(desc(RevenueRecord.period_start)).limit(200))
    ]


@router.get("/mining/manual")
def manual_income(_: Viewer, db: DbSession) -> dict[str, Any]:
    return _json({"rows": _manual_rows(db)})


@router.post("/mining/manual", status_code=status.HTTP_201_CREATED)
def add_manual_income(
    body: ManualIncomeIn, _: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    """What the owner reads from the pool's own dashboard, for a machine the pool's API refuses. It
    counts as money received from then on, and shows as entered by hand."""
    device = db.get(Device, body.device_id)
    if device is None:
        raise _not_found("device_not_found")
    today = accounting.business_today(db)
    if body.day > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="a date in the future")
    at = accounting.make_day_context(db, body.day).start + timedelta(hours=12)
    worth = cfg_service.to_usd(db, body.amount, body.currency, min(at, utcnow()))
    if worth is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"no price known for {body.currency}"
        )
    rate = cfg_service.device_rate_on(db, device.id, body.day)
    if rate is None:
        device_service.add_rate(
            db,
            ctx,
            device,
            effective_from=date(2000, 1, 1),
            mining_recognition=MiningRecognition.MANUAL,
        )
    else:
        rate.mining_recognition = MiningRecognition.MANUAL
    row = RevenueRecord(
        platform_id=imports.platform_id_for(db, "manual"),
        source_record_id=f"manual-mining:{secrets.token_hex(8)}",
        device_id=device.id,
        stream=RevenueStream.MINING,
        nature=RevenueNature.ACTUAL,
        source=RevenueSource.MANUAL_ADJUSTMENT,
        period_start=at,
        period_end=at,
        currency=body.currency,
        gross_amount=body.amount,
        fee_amount=Decimal(0),
        net_amount=body.amount,
        fx_rate_id=worth[1],
        usd_net_amount=worth[0],
        notes=body.note,
    )
    db.add(row)
    db.flush()
    audit.record(db, ctx, "create", "manual_mining_income", row.id, None, {"day": str(body.day)})
    distribution.refresh_from(db, ctx, body.day)
    db.commit()
    return _json({"id": row.id})


@router.delete("/mining/manual/{record_id}", status_code=204)
def delete_manual_income(record_id: int, _: Editor, db: DbSession, ctx: AuditCtx) -> None:
    row = db.get(RevenueRecord, record_id)
    if (row is None or row.source is not RevenueSource.MANUAL_ADJUSTMENT
            or row.source_record_id.startswith(accounting.SALAD_ACTUAL)):  # voided on its page
        raise _not_found("record_not_found")
    day = row.period_start.date()
    audit.record(db, ctx, "delete", "manual_mining_income", row.id, audit.snapshot(row), None)
    db.delete(row)
    db.flush()
    distribution.refresh_from(db, ctx, day)
    db.commit()


@router.get("/machines")
def machines_now(_: Viewer, db: DbSession) -> dict[str, Any]:
    return _json({"machines": machines.summary(db)})


# ---------------------------------------------------------------- telemetry


class GpuReading(BaseModel):
    index: int = Field(ge=0, le=64)
    temp_c: Decimal | None = Field(default=None, ge=-50, le=200)
    memory_temp_c: Decimal | None = Field(default=None, ge=-50, le=200)
    fan_percent: Decimal | None = Field(default=None, ge=0, le=100)
    utilization_percent: Decimal | None = Field(default=None, ge=0, le=100)
    power_w: Decimal | None = Field(default=None, ge=0, le=5000)
    memory_used_mb: int | None = Field(default=None, ge=0)
    memory_total_mb: int | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, max_length=128)
    # The driver's identity for the card (GPU-...), which stays with it across slots and machines,
    # and its PCI address. Older agents send neither and are matched by slot.
    uuid: str | None = Field(default=None, max_length=64)
    bus_id: str | None = Field(default=None, max_length=32)
    # nvidia-smi's pci.sub_device_id ("0x38821462"): who made the card, for its name.
    subsystem: str | None = Field(default=None, max_length=16)


class TelemetryIn(BaseModel):
    gpus: list[GpuReading] = Field(max_length=64)
    uptime_seconds: int | None = Field(default=None, ge=0)
    # The rig's agent posts to the panel on the same machine, so reaching the panel says nothing
    # about the internet: it checks that itself. None from agents that don't check.
    internet: bool | None = None


@router.post("/telemetry", status_code=status.HTTP_202_ACCEPTED)
def telemetry(
    body: TelemetryIn, db: DbSession, authorization: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    """The agent's upload, authorised by its device token. Time is the server's: a wrong clock on
    the rig can't write into another day's accounts."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    device = (
        db.scalars(
            select(Device).where(Device.agent_token_hash == enrolment.hash_secret(token))
        ).first()
        if token
        else None
    )
    if device is None or device.archived_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid_token")
    now = utcnow()
    telemetry_ctx = AuditContext(request_id="telemetry")
    # Each card's reading goes to the machine that holds it: a card split off into its own
    # machine is still reported by this computer's agent (services/card_machines.py).
    routed = card_machines.route(db, device, list(body.gpus))
    inventory_changed = False
    for machine_id, gpus in routed.items():
        machine = device if machine_id == device.id else db.get(Device, machine_id)
        if machine_id != device.id and not gpus:
            continue
        inventory_changed = cards.detect(db, telemetry_ctx, machine, [
            cards.SeenCard(g.index, g.name, g.uuid, g.bus_id, g.memory_total_mb, g.subsystem)
            for g in gpus
        ], now) or inventory_changed
    # Cards are never merged (the owner, 2026-12-10): a second card becomes its own machine.
    split = card_machines.split_extras(db, telemetry_ctx, device)
    if split:
        inventory_changed = True
        routed = card_machines.route(db, device, list(body.gpus))
        for machine in split:
            cards.detect(db, telemetry_ctx, machine, [
                cards.SeenCard(g.index, g.name, g.uuid, g.bus_id, g.memory_total_mb, g.subsystem)
                for g in routed.get(machine.id, [])], now)
    owner = {id(g): machine_id for machine_id, gpus in routed.items() for g in gpus}
    for g in body.gpus:
        db.add(
            TelemetryReading(
                device_id=owner.get(id(g), device.id),
                gpu_index=g.index,
                measured_at=now,
                source=TelemetrySource.AGENT,
                gpu_temp_c=g.temp_c,
                memory_temp_c=g.memory_temp_c,
                fan_percent=g.fan_percent,
                utilization_percent=g.utilization_percent,
                power_w=g.power_w,
                memory_used_mb=g.memory_used_mb,
                memory_total_mb=g.memory_total_mb,
                uptime_seconds=body.uptime_seconds,
                extra={k: v for k, v in (("name", g.name), ("internet", body.internet))
                       if v is not None} or None,
            )
        )
    db.flush()
    if inventory_changed:
        project.after_gpu_inventory_change(db, telemetry_ctx)
    if split:  # their days since the card went in are worked out again, each on its own
        distribution.refresh_from(db, telemetry_ctx, min(
            (c.installed_on for m in split for c in db.scalars(select(DeviceGpu).where(
                DeviceGpu.device_id == m.id)) if c.installed_on), default=now.date()))
    for machine_id in routed:
        alerts.evaluate_temperature(db, db.get(Device, machine_id), now)
    restart = alerts.miner_stalled(db, device, now)
    db.commit()
    return {
        "accepted": len(body.gpus),
        "device": device.name,
        "mining": device.mining_wanted,
        "restart": restart,
        # Never the start command: each agent takes it from its own config, not from a reply.
        "miner": {"kind": device.miner_kind},
    }


class ControlPasswordIn(BaseModel):
    account_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class MiningChoiceIn(BaseModel):
    run: bool
    password: str = Field(min_length=1, max_length=256)


class MiningModeIn(BaseModel):
    mode: Literal["manual", "automatic"]
    password: str = Field(min_length=1, max_length=256)


@router.get("/control/status")
def control_status(principal: CurrentPrincipal, db: DbSession) -> dict[str, bool]:
    return {
        "password_set": auth_service.action_password_hash(db) is not None,
        "is_owner": principal.user.is_owner,
    }


@router.put("/control/password")
def set_control_password(
    body: ControlPasswordIn,
    principal: CurrentPrincipal,
    db: DbSession,
    ctx: AuditCtx,
    settings: AppSettings,
) -> dict[str, bool]:
    """The one password for every action. Only the owner sets it, and they can change it at any
    time, after lending it to someone, with their sign-in password rather than the old one."""
    if not principal.user.is_owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="owner_only")
    if not verify_password(principal.user.password_hash, body.account_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_password")
    try:
        validate_password_strength(
            body.new_password, settings.password_min_length, principal.user.username
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    principal.user.control_password_hash = hash_password(body.new_password)
    audit.record(db, ctx, "update", "control_password", principal.user.id)
    db.commit()
    return {"password_set": True}


@router.post("/devices/{device_id}/mining")
def set_mining(
    device_id: int, body: MiningChoiceIn, _: Admin, db: DbSession, ctx: AuditCtx
) -> dict[str, bool]:
    """The machine's agent picks this up with its next reading, within about a minute."""
    device = db.get(Device, device_id)
    if device is None:
        raise _not_found("device_not_found")
    action_hash = auth_service.action_password_hash(db)
    if action_hash is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="control_password_not_set")
    if not verify_password(action_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_password")
    audit.record(
        db,
        ctx,
        "update",
        "device_mining",
        device.id,
        {"mining_wanted": device.mining_wanted},
        {"mining_wanted": body.run},
    )
    device.mining_wanted = body.run
    db.commit()
    return {"mining_wanted": body.run}


@router.put("/devices/{device_id}/mining-mode")
def set_mining_mode(
    device_id: int, body: MiningModeIn, _: Admin, db: DbSession, ctx: AuditCtx
) -> dict[str, str]:
    """Enable automation only for a device linked to a Clore rental server."""
    device = db.get(Device, device_id)
    if device is None:
        raise _not_found("device_not_found")
    today = accounting.business_today(db)
    linked = db.scalar(select(DevicePlatformLink.id).where(
        DevicePlatformLink.device_id == device.id,
        DevicePlatformLink.role == PlatformRole.RENTAL,
        salad.not_salad_link(),  # the miner control is for a Clore server
        or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= today),
    ))
    if body.mode == "automatic" and not linked:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="rental_link_required")
    action_hash = auth_service.action_password_hash(db)
    if action_hash is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="control_password_not_set")
    if not verify_password(action_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_password")
    before = device.mining_mode
    device.mining_mode = body.mode
    audit.record(db, ctx, "update", "device_mining_mode", device.id,
                 {"mining_mode": before}, {"mining_mode": body.mode})
    db.commit()
    return {"mining_mode": body.mode}


class AgentTokenIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.post("/devices/{device_id}/agent-token")
def new_agent_token(
    device_id: int, body: AgentTokenIn, _: Admin, db: DbSession, ctx: AuditCtx
) -> dict[str, str]:
    """Shown once; only its hash is kept. Replaces any previous token, which cuts off the machine
    using it, so it takes the action password and can't happen with a stray click."""
    device = db.get(Device, device_id)
    if device is None:
        raise _not_found("device_not_found")
    action_hash = auth_service.action_password_hash(db)
    if action_hash is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="control_password_not_set")
    if not verify_password(action_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="wrong_password")
    token = secrets.token_urlsafe(32)
    device.agent_token_hash = enrolment.hash_secret(token)
    # Any install code still live would be a second way in: the machine has its token now.
    device.enroll_code_hash = None
    audit.record(db, ctx, "update", "device_agent_token", device.id, None, {"rotated": True})
    db.commit()
    return {"token": token}


NO_CONTROL_CHARS = r"^[^\x00-\x1f\x7f]*$"


def _install_commands(settings: Settings, code: str) -> dict[str, str]:
    """The one command for the machine's terminal. The panel's public name comes from
    agent_files.panel_url (PUBLIC_BASE_URL when it is https, else the first host it answers to);
    without one the commands carry a placeholder the owner has to replace, rather than a guess.
    `linux` also covers HiveOS."""
    base = agent_files.panel_url(settings) or "https://<panel-host>"
    unix = f"curl -fsSL {base}/agent/install.sh | sudo bash -s -- {code}"
    windows = (
        'powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((irm '
        f'{base}/agent/install.ps1))) -Code {code}"'
    )
    return {"linux": unix, "windows": windows}


def _name_taken(exc: Exception) -> bool:
    if isinstance(exc, IntegrityError):
        diag = getattr(exc.orig, "diag", None)
        return getattr(diag, "constraint_name", None) == "uq_devices_name"
    return str(exc) == "a device with this name already exists"


class MachineCodeIn(BaseModel):
    name: str | None = Field(default=None, max_length=enrolment.NAME_MAX,
                             pattern=NO_CONTROL_CHARS)


def _code_reply(device: Device, code: str, settings: Settings) -> dict[str, Any]:
    return {"device_id": device.id, "name": device.name, "code": code,
            "commands": _install_commands(settings, code)}


@router.post("/machines/code")
def new_machine_code(
    body: MachineCodeIn, _: Admin, db: DbSession, ctx: AuditCtx, settings: AppSettings
) -> dict[str, Any]:
    """Add a graphics machine: it is made now with a code its install command swaps for the agent
    token. The code is shown once and works until it is used or replaced; only its hash is
    kept. Without a name the machine takes its host name when it enrols."""
    try:
        device, code = enrolment.new_machine(db, ctx, body.name)
    except (IntegrityError, device_service.DeviceError) as exc:
        # The free name looked for was taken meanwhile by another request: seen by create_device's
        # check, or by the unique index when both got past the check at once.
        db.rollback()
        if not _name_taken(exc):
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, detail="name_taken") from exc
    db.commit()
    return _code_reply(device, code, settings)


@router.post("/machines/{device_id}/code")
def new_code_for_machine(
    device_id: int, _: Admin, db: DbSession, ctx: AuditCtx, settings: AppSettings
) -> dict[str, Any]:
    """A new code for a graphics machine, enrolled or not. Its previous code stops working now;
    once the new one is used, the machine's previous agent token stops working too."""
    device = db.get(Device, device_id)
    if device is None or device.archived_at is not None:
        raise _not_found("device_not_found")
    try:
        code = enrolment.reissue_code(db, ctx, device)
    except enrolment.NotGpu as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="not_gpu") from exc
    db.commit()
    return _code_reply(device, code, settings)


class AsicIn(BaseModel):
    name: str | None = Field(default=None, max_length=enrolment.NAME_MAX,
                             pattern=NO_CONTROL_CHARS)
    ip: str = Field(min_length=1, max_length=64)


class AsicIpIn(BaseModel):
    ip: str = Field(min_length=1, max_length=64)


def _asic_reply(device: Device, found: asic.Probe) -> dict[str, Any]:
    return {"device_id": device.id, "name": device.name, "reachable": found.reachable,
            "kind": found.kind, "model": found.model}


def _asic_error(exc: ValueError) -> HTTPException:
    if isinstance(exc, asic.BadIp):
        return _bad("bad_ip")
    if isinstance(exc, asic.IpInUse):
        return HTTPException(status.HTTP_409_CONFLICT, detail="ip_in_use")
    return HTTPException(status.HTTP_409_CONFLICT, detail="not_asic")


@router.post("/machines/asic")
def add_asic(body: AsicIn, _: Admin, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    """Add an ASIC by its IP on the local network: it is asked what it is (read-only, a few
    seconds) and saved whether it answers or not."""
    try:
        device, found = asic.add(db, ctx, body.name, body.ip)
    except (asic.BadIp, asic.IpInUse) as exc:
        db.rollback()
        raise _asic_error(exc) from exc
    except (IntegrityError, device_service.DeviceError) as exc:
        db.rollback()
        if not _name_taken(exc):
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, detail="name_taken") from exc
    db.commit()
    return _asic_reply(device, found)


@router.put("/machines/{device_id}/ip")
def change_asic_ip(
    device_id: int, body: AsicIpIn, _: Admin, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    """Put a wrong IP right, with the same rules as adding."""
    device = db.get(Device, device_id)
    if device is None or device.archived_at is not None:
        raise _not_found("device_not_found")
    try:
        found = asic.change_ip(db, ctx, device, body.ip)
    except (asic.BadIp, asic.IpInUse, asic.NotAsic) as exc:
        db.rollback()
        raise _asic_error(exc) from exc
    db.commit()
    return _asic_reply(device, found)


class EnrollIn(BaseModel):
    code: str = Field(min_length=1, max_length=256)
    hostname: str | None = Field(default=None, max_length=255)


@router.post("/agent/enroll")
def agent_enroll(body: EnrollIn, request: Request, db: DbSession) -> dict[str, Any]:
    """The install script swaps its code for the machine's token, which is given only here.
    No sign-in: the code is the proof. A wrong or used code get the same answer. `os`, `miner`
    and `miner_start` stay for older install scripts; codes made now leave them empty."""
    try:
        device, token = enrolment.enroll(db, body.code, client_ip(request), body.hostname)
    except enrolment.EnrolError as exc:
        if str(exc) == "too_many_attempts":
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, detail="too_many_attempts",
                headers={"Retry-After": str(int(enrolment.FAIL_WINDOW.total_seconds()))},
            ) from None
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid_code") from None
    return {"token": token, "device": device.name, "os": device.agent_os,
            "miner": device.miner_kind, "miner_start": device.miner_start}


@router.get("/monitoring")
def monitoring(_: Viewer, db: DbSession) -> dict[str, Any]:
    now = utcnow()
    offline_after = cfg_service.offline_after(db, now)  # the "mark offline after" setting
    out = []
    for d in db.scalars(select(Device).where(Device.archived_at.is_(None)).order_by(Device.name)):
        last = db.scalar(
            select(func.max(TelemetryReading.measured_at)).where(TelemetryReading.device_id == d.id)
        )
        readings = (
            db.scalars(
                select(TelemetryReading)
                .where(TelemetryReading.device_id == d.id, TelemetryReading.measured_at == last)
                .order_by(TelemetryReading.gpu_index)
            ).all()
            if last
            else []
        )
        snap = device_service.current_snapshot(db, d.id)
        snap_fresh = bool(snap and now - snap.captured_at <= STALE_AFTER)
        # The installed cards by model, from the inventory: known even when no reading has come in.
        models = db.scalars(
            select(GpuModel.model_name).join(DeviceGpu, DeviceGpu.gpu_model_id == GpuModel.id)
            .where(DeviceGpu.device_id == d.id, DeviceGpu.removed_on.is_(None))
            .order_by(DeviceGpu.slot, DeviceGpu.id)
        ).all()
        out.append(
            {
                "id": d.id,
                "name": d.name,
                "device_type": d.device_type.value,
                "cards": list(models),
                "rated_power_w": machines.rated_power(db, d.id),
                "agent_configured": d.agent_token_hash is not None,
                "enrolment": enrolment.state(db, d, last),
                "mining_wanted": d.mining_wanted,
                "mining_mode": d.mining_mode,
                "rental_linked": bool(db.scalar(select(DevicePlatformLink.id).where(
                    DevicePlatformLink.device_id == d.id,
                    DevicePlatformLink.role == PlatformRole.RENTAL,
                    salad.not_salad_link(),  # a Clore server
                    or_(DevicePlatformLink.active_to.is_(None),
                        DevicePlatformLink.active_to >= accounting.business_today(db)),
                ))),
                "telemetry_at": last,
                "telemetry_fresh": bool(last and now - last <= offline_after),
                "state": snap.state.value if snap_fresh else "unknown",
                "online": snap.online if snap_fresh else None,
                "state_at": snap.captured_at if snap else None,
                "gpus": [
                    {
                        "index": r.gpu_index,
                        "name": (r.extra or {}).get("name"),
                        "temp_c": r.gpu_temp_c,
                        "memory_temp_c": r.memory_temp_c,
                        "fan_percent": r.fan_percent,
                        "utilization_percent": r.utilization_percent,
                        "power_w": r.power_w,
                        "memory_used_mb": r.memory_used_mb,
                        "memory_total_mb": r.memory_total_mb,
                        "fan_rpm": r.fan_rpm,
                        "hashrate_hs": (r.extra or {}).get("hashrate_hs"),
                    }
                    for r in readings
                ],
            }
        )
    return _json({"devices": out})


# ---------------------------------------------------------------- alerts


def _alert_out(a: Alert) -> dict[str, Any]:
    return {
        "id": a.id,
        "kind": a.kind.value,
        "severity": a.severity.value,
        "device_id": a.device_id,
        "message": a.message,
        "triggered_at": a.triggered_at,
        "last_seen_at": a.last_seen_at,
        "acknowledged_at": a.acknowledged_at,
        "resolved_at": a.resolved_at,
    }


@router.get("/alerts")
def list_alerts(_: Viewer, db: DbSession, include_resolved: bool = False) -> list[dict[str, Any]]:
    query = select(Alert).order_by(desc(Alert.triggered_at)).limit(200)
    if not include_resolved:
        query = query.where(Alert.resolved_at.is_(None))
    return _json([_alert_out(a) for a in db.scalars(query)])


@router.post("/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, principal: Editor, db: DbSession) -> dict[str, Any]:
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise _not_found("alert_not_found")
    alert.acknowledged_at, alert.acknowledged_by = utcnow(), principal.user.id
    db.commit()
    return _json(_alert_out(alert))


class RuleIn(BaseModel):
    kind: AlertKind
    device_id: int | None = None
    threshold: Decimal | None = Field(default=None, ge=0)
    severity: AlertSeverity = AlertSeverity.WARNING
    is_enabled: bool = True


def _rule_out(r: AlertRule) -> dict[str, Any]:
    return {
        "id": r.id,
        "kind": r.kind.value,
        "device_id": r.device_id,
        "threshold": r.threshold,
        "severity": r.severity.value,
        "is_enabled": r.is_enabled,
    }


@router.get("/alert-rules")
def list_rules(_: Viewer, db: DbSession) -> list[dict[str, Any]]:
    return _json([_rule_out(r) for r in db.scalars(select(AlertRule).order_by(AlertRule.id))])


@router.post("/alert-rules", status_code=status.HTTP_201_CREATED)
def add_rule(body: RuleIn, principal: Editor, db: DbSession, ctx: AuditCtx) -> dict[str, Any]:
    if body.kind is AlertKind.SYNC_FAILED:
        raise _bad("failed syncs always alert; no rule is needed")
    if body.kind is AlertKind.TEMPERATURE_HIGH and body.threshold is None:
        raise _bad("a temperature rule needs a limit")
    rule = AlertRule(**body.model_dump(), created_by=principal.user.id)
    db.add(rule)
    db.flush()
    audit.record(
        db,
        ctx,
        "create",
        "alert_rule",
        rule.id,
        None,
        {"kind": rule.kind.value, "threshold": rule.threshold},
    )
    db.commit()
    return _json(_rule_out(rule))


class RulePatch(BaseModel):
    threshold: Decimal | None = Field(default=None, ge=0)
    is_enabled: bool | None = None


@router.patch("/alert-rules/{rule_id}")
def edit_rule(
    rule_id: int, body: RulePatch, _: Editor, db: DbSession, ctx: AuditCtx
) -> dict[str, Any]:
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        raise _not_found("rule_not_found")
    old = {"threshold": rule.threshold, "is_enabled": rule.is_enabled}
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(rule, key, value)
    audit.record(
        db,
        ctx,
        "update",
        "alert_rule",
        rule.id,
        old,
        {"threshold": rule.threshold, "is_enabled": rule.is_enabled},
    )
    db.commit()
    return _json(_rule_out(rule))
