"""Operator commands.

    python -m app.cli create-admin --username admin --display-name "Owner"
    python -m app.cli create-admin --username admin --password-stdin < secret.txt
    python -m app.cli add-miner --coin kas --address <address> --worker rig3060 --device "Rig 3060"

The password is read from an interactive prompt (not echoed) or from stdin; it is never
accepted as a command-line argument, where it would end up in shell history.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
from collections.abc import Callable
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.money import ZERO
from app.db.session import get_sessionmaker
from app.models import (
    Device,
    DevicePlatformLink,
    IntegrationAccount,
    Platform,
    TelemetryReading,
    User,
)
from app.models.common import DeviceType, MiningRecognition, PlatformRole, Role
from app.services import auth as auth_service
from app.services import devices as device_service
from app.services import machines, project
from app.services import settings as cfg_service
from app.services.accounting import business_today
from app.services.audit import AuditContext

CLI_AUDIT = AuditContext(user_id=None, ip_address=None, request_id="cli")
RENTAL_DEVICE = "@rental"
ADDRESS = re.compile(r"[A-Za-z0-9:._-]{10,200}")


def create_admin(
    db: Session, username: str, display_name: str, password: str, allow_additional: bool = False
) -> User:
    active_admins = db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == Role.ADMIN, User.is_active.is_(True))
    )
    if active_admins and not allow_additional:
        raise auth_service.UserRuleError(
            "an active admin already exists; use --allow-additional to add another"
        )
    user = auth_service.create_user(
        db,
        get_settings(),
        CLI_AUDIT,
        username=username,
        display_name=display_name,
        password=password,
        role=Role.ADMIN,
    )
    db.commit()
    return user


def move_readings(db: Session, card: str, device: Device) -> int:
    """Sensor readings of this card model that landed on another device, as happens when a machine
    uses another's token. They are real readings, so they go to the right device."""
    rows = db.scalars(
        select(TelemetryReading).where(
            TelemetryReading.device_id != device.id,
            TelemetryReading.extra["name"].as_string().contains(card),
        )
    ).all()
    taken = set(
        db.execute(
            select(TelemetryReading.gpu_index, TelemetryReading.measured_at).where(
                TelemetryReading.device_id == device.id
            )
        ).all()
    )
    moved = 0
    for row in rows:
        if (row.gpu_index, row.measured_at) in taken:
            db.delete(row)
        else:
            row.device_id = device.id
            moved += 1
    db.flush()
    return moved


def set_owner(db: Session, username: str) -> str:
    """Only from the machine itself, for an install where the first account wasn't the owner's."""
    user = db.scalars(select(User).where(User.username == username.strip().lower())).first()
    if user is None or user.role != Role.ADMIN:
        raise ValueError(f"{username} isn't an admin account")
    before = auth_service.owner_of(db)
    if before is not None and before.id != user.id:
        kept = before.control_password_hash
        before.is_owner, before.control_password_hash = False, None
        db.flush()
        user.control_password_hash = kept
    user.is_owner = True
    db.commit()
    return f"{user.username} is now the owner"


def _count_pool_income(db: Session, device: Device, today: date) -> None:
    """A machine that had income typed in by hand now has a pool to read: from today the pool's
    figures count. Earlier days keep what was entered, and nothing is counted twice."""
    from app.api.project import COPIED_RATE_FIELDS

    rate = cfg_service.device_rate_on(db, device.id, today)
    if rate is None or rate.mining_recognition is not MiningRecognition.MANUAL:
        return
    if rate.effective_from == today:
        rate.mining_recognition = MiningRecognition.PLATFORM_REPORTED
        return
    kept = {k: getattr(rate, k) for k in COPIED_RATE_FIELDS if k != "mining_recognition"}
    device_service.add_rate(
        db,
        CLI_AUDIT,
        device,
        effective_from=today,
        **kept,
        mining_recognition=MiningRecognition.PLATFORM_REPORTED,
    )


def add_miner(
    db: Session,
    coin: str,
    address: str,
    worker: str,
    device_name: str,
    watts: int | None = None,
    card: str | None = None,
) -> str:
    """Ties a pool worker to its machine in one step, making the machine and the account when
    missing. Safe to repeat. Watts are for a machine the sensor agent can't read. The device
    "@rental" means the one machine linked to a rental server, whatever it has been renamed to."""
    if not ADDRESS.fullmatch(address):
        raise ValueError(f"{address!r} isn't a wallet address")
    if device_name == RENTAL_DEVICE:
        from app.services import salad  # "@rental" is the Clore server, not a Salad machine

        found = set(
            db.scalars(
                select(DevicePlatformLink.device_id).where(
                    DevicePlatformLink.role == PlatformRole.RENTAL, salad.not_salad_link()
                )
            )
        )
        if len(found) != 1:
            raise ValueError(f"{worker}: expected one rental device, found {len(found)}")
        device = db.get(Device, found.pop())
    else:
        device = db.scalars(select(Device).where(Device.name == device_name)).first()
    made = device is None
    if device is None:
        device = device_service.create_device(
            db,
            CLI_AUDIT,
            name=device_name,
            device_type=DeviceType.GPU_RIG,
            other_components_cost_usd=ZERO,
            assembly_cost_usd=ZERO,
            shipping_customs_cost_usd=ZERO,
            notes="Added with the add-miner command.",
        )
    today = business_today(db)
    if watts is not None and cfg_service.device_rate_on(db, device.id, today) is None:
        device_service.add_rate(
            db,
            CLI_AUDIT,
            device,
            effective_from=date(2000, 1, 1),
            mining_recognition=MiningRecognition.PLATFORM_REPORTED,
            power_w_mining=watts,
        )
    platform = db.scalars(select(Platform).where(Platform.code == "kryptex")).one()
    label = f"{coin.upper()} {address[:10]}"
    account = db.scalars(
        select(IntegrationAccount).where(
            IntegrationAccount.platform_id == platform.id, IntegrationAccount.label == label
        )
    ).first()
    if account is None:
        account = IntegrationAccount(
            platform_id=platform.id, label=label, config={"coin": coin.lower(), "address": address}
        )
        db.add(account)
        db.flush()
    link = db.scalars(
        select(DevicePlatformLink).where(
            DevicePlatformLink.integration_account_id == account.id,
            DevicePlatformLink.external_id == worker,
            DevicePlatformLink.role == PlatformRole.MINING,
        )
    ).first()
    if link is None:
        db.add(
            DevicePlatformLink(
                device_id=device.id,
                integration_account_id=account.id,
                role=PlatformRole.MINING,
                external_id=worker,
                active_from=today,
            )
        )
    elif link.device_id != device.id:
        raise ValueError(f"{worker} is already linked to another device")
    _count_pool_income(db, device, today)
    project.sync_ownership(db, CLI_AUDIT, today)
    moved = move_readings(db, card, device) if card else 0
    db.commit()
    note = f", {moved} misplaced readings moved here" if moved else ""
    return f"{worker} -> {device.name}{' (new device)' if made else ''}, account {label}{note}"


def _read_password(from_stdin: bool, prompt: Callable[[str], str] = getpass.getpass) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = prompt("Password: ")
    if first != prompt("Repeat password: "):
        raise SystemExit("passwords do not match")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create the administrator account")
    p.add_argument("--username", required=True)
    p.add_argument("--display-name", default="Administrator")
    p.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from the first line of stdin",
    )
    p.add_argument(
        "--allow-additional",
        action="store_true",
        help="create even if an active admin already exists",
    )
    r = sub.add_parser("read-machines", help="read the ASICs on the local network")
    r.add_argument("--file", help="machines.list: its lines not in the panel yet are added first")
    o = sub.add_parser("set-owner", help="make this account the one holding the action password")
    o.add_argument("--username", required=True)
    m = sub.add_parser("add-miner", help="tie a pool worker to its machine")
    m.add_argument("--coin", required=True)
    m.add_argument("--address", required=True)
    m.add_argument("--worker", required=True)
    m.add_argument("--device", required=True, help="device name; made if it doesn't exist")
    m.add_argument("--watts", type=int, help="for a machine the sensor agent can't read")
    m.add_argument("--card", help="card model on this machine; its misplaced readings move here")
    args = parser.parse_args(argv)

    if args.command == "read-machines":
        with get_sessionmaker()() as db:
            outcome = machines.read_all(db, machines.parse_list(args.file) if args.file else None)
        print(json.dumps(outcome))
        return 0
    if args.command == "set-owner":
        with get_sessionmaker()() as db:
            try:
                print(set_owner(db, args.username))
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        return 0
    if args.command == "add-miner":
        with get_sessionmaker()() as db:
            try:
                print(
                    add_miner(
                        db, args.coin, args.address, args.worker, args.device, args.watts, args.card
                    )
                )
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        return 0

    if args.command == "create-admin":
        password = _read_password(args.password_stdin)
        with get_sessionmaker()() as db:
            try:
                user = create_admin(
                    db, args.username, args.display_name, password, args.allow_additional
                )
            except (auth_service.UserRuleError, ValueError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            print(f"created admin '{user.username}' (id {user.id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
