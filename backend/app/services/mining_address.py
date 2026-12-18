"""A machine starts mining to another wallet address on the same pool.

Kryptex keeps each address's figures apart, so the new address is its own account. From the day
the owner gives, the machine's worker is linked to the new account; its link to the old address
ends the day before. The old address stays tracked: other machines may still mine to it, and
what it holds is still the partners' until Kryptex pays it out. Once nothing mines to it and its
balance is empty, the mining page stops listing it.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models import Device, DevicePlatformLink, IntegrationAccount
from app.models.common import PlatformRole
from app.services import accounting, audit, distribution, imports, sync
from app.services.audit import AuditContext

COPIED = ("price_id", "hashrate_unit")


class AddressError(ValueError):
    pass


def _kryptex_accounts(db: Session, coin: str) -> list[IntegrationAccount]:
    platform_id = imports.platform_id_for(db, "kryptex")
    return [a for a in db.scalars(select(IntegrationAccount).where(
        IntegrationAccount.platform_id == platform_id).order_by(IntegrationAccount.id))
        if str(a.config.get("coin", "")).lower() == coin]


def _label(db: Session, coin: str, address: str) -> str:
    taken = set(db.scalars(select(IntegrationAccount.label)))
    for size in (10, 16, 24, 200):
        label = f"{coin.upper()} {address[:size]}"
        if label not in taken:
            return label
    raise AddressError("this coin and address already exist")


def change_address(
    db: Session, ctx: AuditContext, device: Device, coin: str, address: str, worker: str,
    start: date,
) -> IntegrationAccount:
    coin, address, worker = coin.strip().lower(), address.strip(), worker.strip()
    if start > accounting.business_today(db):
        raise AddressError("the day can't be after today")
    accounts = _kryptex_accounts(db, coin)
    by_id = {a.id: a for a in accounts}
    old_links = list(db.scalars(select(DevicePlatformLink).where(
        DevicePlatformLink.device_id == device.id,
        DevicePlatformLink.role == PlatformRole.MINING,
        DevicePlatformLink.integration_account_id.in_(list(by_id) or [-1]),
        or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= start),
    )))
    account = next((a for a in accounts if a.config.get("address") == address), None)
    if account is not None and any(link.integration_account_id == account.id
                                   for link in old_links):
        raise AddressError(f"{device.name} already mines to this address")
    taken = None
    if account is not None:
        taken = db.scalar(select(Device.name).join(
            DevicePlatformLink, DevicePlatformLink.device_id == Device.id).where(
            DevicePlatformLink.integration_account_id == account.id,
            DevicePlatformLink.external_id == worker,
            DevicePlatformLink.role == PlatformRole.MINING,
            or_(DevicePlatformLink.active_to.is_(None), DevicePlatformLink.active_to >= start),
        ))
    if taken:
        raise AddressError(f"worker {worker} on this address is already {taken}")

    if account is None:
        model = by_id.get(old_links[0].integration_account_id) if old_links else (
            accounts[0] if accounts else None)
        config = {"coin": coin, "address": address}
        if model is not None:
            config |= {k: model.config[k] for k in COPIED if model.config.get(k)}
        account = IntegrationAccount(
            platform_id=imports.platform_id_for(db, "kryptex"),
            label=_label(db, coin, address), config=config,
        )
        db.add(account)
        db.flush()
        audit.record(db, ctx, "create", "integration_account", account.id, None,
                     {"label": account.label, "replaces_for": device.name})

    for link in old_links:
        before = {"active_to": link.active_to}
        if link.active_from < start:
            link.active_to = start - timedelta(days=1)
            audit.record(db, ctx, "update", "device_platform_link", link.id, before,
                         {"active_to": link.active_to, "why": "new wallet address"})
        else:  # it started on or after that day: it never had a day of its own
            audit.record(db, ctx, "delete", "device_platform_link", link.id, before, None)
            db.execute(delete(DevicePlatformLink).where(DevicePlatformLink.id == link.id))
    db.flush()
    for old_id in {link.integration_account_id for link in old_links}:
        still = db.scalar(select(DevicePlatformLink.id).where(
            DevicePlatformLink.integration_account_id == old_id,
            DevicePlatformLink.active_to.is_(None)).limit(1))
        if still is None:
            old = by_id[old_id]
            old.config = {**old.config, "replaced_by": account.id}

    link = DevicePlatformLink(device_id=device.id, integration_account_id=account.id,
                              role=PlatformRole.MINING, external_id=worker, active_from=start)
    db.add(link)
    db.flush()
    sync.backfill_links(db, link)
    audit.record(db, ctx, "create", "device_platform_link", link.id, None,
                 {"device_id": device.id, "external_id": worker, "account": account.label})
    distribution.refresh_from(db, ctx, start)
    return account
