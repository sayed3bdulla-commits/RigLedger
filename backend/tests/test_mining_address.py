"""A machine moves to a new wallet address on the same pool, from a day the owner gives."""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models import DevicePlatformLink, DeviceStatusSnapshot, IntegrationAccount
from app.models.common import IntegrationStatus, PlatformRole
from app.services import accounting, imports, mining_address, sync
from app.services.audit import AuditContext
from tests.test_accounting import device
from tests.test_integrations import Fake, settings

CTX = AuditContext(request_id="test")


def kryptex(db, address):
    account = IntegrationAccount(platform_id=imports.platform_id_for(db, "kryptex"),
                                 label=f"PRL {address}",
                                 config={"coin": "prl", "address": address, "price_id": "pearl-2"})
    db.add(account)
    db.flush()
    return account


def link(db, dev, account, worker, start):
    row = DevicePlatformLink(device_id=dev.id, integration_account_id=account.id,
                             role=PlatformRole.MINING, external_id=worker, active_from=start)
    db.add(row)
    db.flush()
    return row


def test_the_machine_moves_to_the_new_address_and_the_old_one_is_kept(db):
    today = accounting.business_today(db)
    rig = device(db, name="Rig")
    old = kryptex(db, "prl1old")
    old_link = link(db, rig, old, "rig1", today - timedelta(days=30))
    start = today - timedelta(days=2)
    new = mining_address.change_address(db, CTX, rig, "PRL", "prl1new", "rig1", start)
    assert new.id != old.id and new.config == {"coin": "prl", "address": "prl1new",
                                               "price_id": "pearl-2"}
    assert old_link.active_to == start - timedelta(days=1)
    assert old.config["replaced_by"] == new.id  # nothing else mines to it
    [new_link] = db.scalars(select(DevicePlatformLink).where(
        DevicePlatformLink.integration_account_id == new.id)).all()
    assert (new_link.device_id, new_link.external_id, new_link.active_from) == (
        rig.id, "rig1", start)
    # Read once straight away, with the same requests an hourly pass makes for one account.
    run = sync.run_one(db, settings(), new, transport=httpx.MockTransport(Fake()),
                       sleep=lambda _s: None)
    assert run.error is None and new.status is IntegrationStatus.OK
    snap = db.scalars(select(DeviceStatusSnapshot).where(
        DeviceStatusSnapshot.integration_account_id == new.id)).first()
    assert snap is not None and snap.device_id == rig.id


def test_an_address_another_machine_still_uses_is_not_marked_replaced(db):
    today = accounting.business_today(db)
    rig, pc = device(db, name="Rig"), device(db, name="PC")
    old = kryptex(db, "prl1old")
    link(db, rig, old, "rig1", today - timedelta(days=30))
    link(db, pc, old, "pc1", today - timedelta(days=30))
    mining_address.change_address(db, CTX, rig, "prl", "prl1new", "rig1", today)
    assert "replaced_by" not in old.config


def test_the_same_address_twice_is_refused(db):
    today = accounting.business_today(db)
    rig = device(db, name="Rig")
    link(db, rig, kryptex(db, "prl1old"), "rig1", today - timedelta(days=30))
    mining_address.change_address(db, CTX, rig, "prl", "prl1new", "rig1", today)
    with pytest.raises(mining_address.AddressError):
        mining_address.change_address(db, CTX, rig, "prl", "prl1new", "rig1", today)


def test_a_machine_with_no_link_yet_is_simply_linked(db):
    rig = device(db, name="Rig")
    kryptex(db, "prl1old")
    new = mining_address.change_address(db, CTX, rig, "prl", "prl1new", "rental1",
                                        accounting.business_today(db))
    assert new.config["price_id"] == "pearl-2"  # same coin, same price source


def test_moving_a_machine_and_changing_its_address_through_the_api(api, monkeypatch):
    from types import SimpleNamespace

    from app.models.common import Role
    from app.services import cards, project
    from tests.test_cards import seen
    from tests.test_integrations import ACTION_PASSWORD, logged_in, set_action_password

    with api.session() as s:
        rig = device(s, name="Rig")
        cards.detect(s, CTX, rig, [seen(0, "GPU-route-0001")], accounting.utcnow())
        project.save_project(s, CTX, None, "Old", [{"name": "X", "amount_usd": "1"}], [rig.id], [])
        new = project.save_project(s, CTX, None, "New", [{"name": "Y", "amount_usd": "1"}], [], [])
        s.commit()
        rig_id, new_id = rig.id, new.id
    client = logged_in(api, Role.ADMIN)
    set_action_password(client)
    today = accounting.utcnow().date().isoformat()
    move = {"device_id": rig_id, "from_day": today}
    signed = {"X-CSRF-Token": client.csrf, "X-Action-Password": ACTION_PASSWORD}
    moved = client.http.post(f"/api/projects/{new_id}/move-device", json=move, headers=signed)
    assert moved.status_code == 200, moved.text
    by_name = {p["name"]: p for p in moved.json()["projects"]}
    assert [r["id"] for r in by_name["New"]["rigs"]] == [rig_id] and by_name["Old"]["rigs"] == []

    # No request leaves the test: the immediate read of the new address is stood in for.
    monkeypatch.setattr(sync, "run_one", lambda *_a, **_k: SimpleNamespace(
        status=IntegrationStatus.OK, error=None))
    body = {"coin": "prl", "address": "prl1routenew", "worker": "rental1", "from_day": today}
    url = f"/api/devices/{rig_id}/mining-address"
    done = client.http.post(url, json=body, headers=signed)
    assert done.status_code == 200, done.text
    assert done.json()["read"] == "ok" and done.json()["label"].startswith("PRL prl1routen")
