from datetime import datetime
from datetime import timezone
from http import HTTPStatus
import logging

import pytest
from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy.orm import Session

from givvi.accounts.services import reapply_account_deletions
from givvi.errors import JsonFormatter
from givvi.events import services as event_services
from givvi.models import AccountDeletionRecord
from givvi.models import EmailMessage
from givvi.models import GiftReservation
from givvi.models import User


def register(client, app, email: str) -> str:
    csrf = client.get("/api/auth/csrf").json["csrf_token"]
    response = client.post("/api/auth/register", json={
        "name": email, "email": email, "password": "correct horse battery staple",
    }, headers={"X-CSRF-Token": csrf, "Origin": app.config["APP_ORIGIN"]})
    assert response.status_code == HTTPStatus.CREATED
    return response.json["csrf_token"]


def mutate(client, app, csrf: str, path: str, method: str = "POST", body: dict | None = None):
    return client.open(path, method=method, json=body or {}, headers={
        "X-CSRF-Token": csrf, "Origin": app.config["APP_ORIGIN"],
    })


@pytest.fixture
def reservation_context(account_app):
    with account_app.extensions["database"].connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
    users = {}
    for name in ("admin", "owner", "viewer", "other"):
        client = account_app.test_client()
        users[name] = (client, register(client, account_app, f"{name}@example.com"))
    admin, admin_csrf = users["admin"]
    events = []
    for index in range(2):
        response = mutate(admin, account_app, admin_csrf, "/api/events", body={
            "name": f"Event {index}", "exchange_date": "2026-12-20", "time_zone": "UTC",
        })
        event_id = response.json["event"]["id"]
        entries = {}
        for name in ("owner", "viewer", "other"):
            entry = mutate(admin, account_app, admin_csrf, f"/api/events/{event_id}/participants", body={"name": name})
            entries[name] = entry.json["participant"]["id"]
        invite = mutate(admin, account_app, admin_csrf, f"/api/events/{event_id}/invite-link")
        token = invite.json["link"].split("#token=", 1)[1]
        for name, entry_id in entries.items():
            client, csrf = users[name]
            assert mutate(client, account_app, csrf, f"/api/events/{event_id}/claim", body={
                "participant_id": entry_id, "token": token,
            }).status_code == HTTPStatus.OK
        events.append((event_id, entries))
    owner, owner_csrf = users["owner"]
    gift = mutate(owner, account_app, owner_csrf, "/api/wishlist/gifts", body={"name": "Gift"}).json["gift"]
    return account_app, users, events, gift


def wishlist_path(event: tuple, target: str = "owner") -> str:
    event_id, entries = event
    return f"/api/events/{event_id}/participants/{entries[target]}/wishlist"


def test_reservations_are_global_anonymous_and_cancellable(reservation_context) -> None:
    app, users, events, gift = reservation_context
    viewer, csrf = users["viewer"]
    other, other_csrf = users["other"]
    first = wishlist_path(events[0])
    second = wishlist_path(events[1])
    action = f"{first}/gifts/{gift['id']}/reservation"

    initial = other.get(second)
    assert viewer.get(first).json["gifts"][0]["reservation"] == "available"
    assert mutate(viewer, app, csrf, action).status_code == HTTPStatus.CREATED
    assert other.get(second, headers={"If-None-Match": initial.headers["ETag"]}).status_code == HTTPStatus.OK
    assert viewer.get(second).json["gifts"][0]["reservation"] == "mine"
    other_gift = other.get(second).json["gifts"][0]
    assert other_gift["reservation"] == "reserved"
    assert other_gift == {**gift, "reservation": "reserved"}
    assert mutate(other, app, other_csrf, action).status_code == HTTPStatus.CONFLICT
    assert mutate(other, app, other_csrf, action, method="DELETE").status_code == HTTPStatus.NOT_FOUND
    assert mutate(viewer, app, csrf, action, method="DELETE").status_code == HTTPStatus.OK
    assert other.get(second).json["gifts"][0]["reservation"] == "available"


def test_owner_responses_and_errors_do_not_disclose_reservations(reservation_context) -> None:
    app, users, events, gift = reservation_context
    owner, owner_csrf = users["owner"]
    viewer, csrf = users["viewer"]
    path = wishlist_path(events[0])
    action = f"{path}/gifts/{gift['id']}/reservation"
    original_etag = owner.get(path).headers["ETag"]
    assert mutate(viewer, app, csrf, action).status_code == HTTPStatus.CREATED

    assert owner.get("/api/wishlist").json["gifts"][0] == gift
    assert owner.get(path).json["gifts"][0] == gift
    assert owner.get(path, headers={"If-None-Match": original_etag}).status_code == HTTPStatus.NOT_MODIFIED
    assert mutate(owner, app, owner_csrf, action).status_code == HTTPStatus.NOT_FOUND
    assert mutate(owner, app, owner_csrf, action, method="DELETE").status_code == HTTPStatus.NOT_FOUND
    edited = mutate(owner, app, owner_csrf, f"/api/wishlist/gifts/{gift['id']}", method="PATCH", body={"name": "Edited"})
    assert "reservation" not in edited.json["gift"]
    reordered = mutate(owner, app, owner_csrf, "/api/wishlist/order", method="PATCH", body={
        "gift_ids": [gift["id"]], "order_version": 1,
    })
    assert "reservation" not in reordered.json["gifts"][0]
    assert viewer.get(path).json["gifts"][0]["reservation"] == "mine"


def test_reservation_access_checks_precede_status_lookup(reservation_context) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    path = wishlist_path(events[0])
    action = f"{path}/gifts/{gift['id']}/reservation"
    wrong_wishlist = f"{wishlist_path(events[0], 'other')}/gifts/{gift['id']}/reservation"

    assert mutate(admin, app, admin_csrf, action).status_code == HTTPStatus.NOT_FOUND
    assert mutate(viewer, app, csrf, wrong_wishlist).status_code == HTTPStatus.NOT_FOUND
    assert viewer.post(action, json={}).status_code == HTTPStatus.FORBIDDEN
    assert mutate(viewer, app, csrf, action).status_code == HTTPStatus.CREATED
    assert mutate(admin, app, admin_csrf, action).status_code == HTTPStatus.NOT_FOUND
    assert mutate(viewer, app, csrf, wrong_wishlist).status_code == HTTPStatus.NOT_FOUND


def test_unauthorized_errors_are_independent_of_reservation_state(reservation_context) -> None:
    app, users, events, gift = reservation_context
    owner, owner_csrf = users["owner"]
    admin, admin_csrf = users["admin"]
    viewer, viewer_csrf = users["viewer"]
    path = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"

    def errors():
        responses = [
            mutate(owner, app, owner_csrf, path),
            mutate(owner, app, owner_csrf, path, method="DELETE"),
            mutate(admin, app, admin_csrf, path),
        ]
        return [(response.status_code, {key: value for key, value in response.json.items() if key != "request_id"})
                for response in responses]

    before = errors()
    assert mutate(viewer, app, viewer_csrf, path).status_code == HTTPStatus.CREATED
    assert errors() == before
    assert all(status == HTTPStatus.NOT_FOUND for status, _ in before)


def test_reservation_actions_do_not_log_private_identifiers(reservation_context, caplog) -> None:
    app, users, events, gift = reservation_context
    viewer, viewer_csrf = users["viewer"]
    other, other_csrf = users["other"]
    path = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"
    with Session(app.extensions["database"]) as database:
        viewer_id = database.scalar(select(User.id).where(User.email == "viewer@example.com"))
        owner_id = database.scalar(select(User.id).where(User.email == "owner@example.com"))
    assert viewer_id is not None and owner_id is not None

    with caplog.at_level(logging.INFO, logger=app.logger.name):
        assert mutate(viewer, app, viewer_csrf, path).status_code == HTTPStatus.CREATED
        assert mutate(other, app, other_csrf, path).status_code == HTTPStatus.CONFLICT
    records = [record for record in caplog.records if record.name == app.logger.name]
    assert [record.status for record in records] == [HTTPStatus.CREATED, HTTPStatus.CONFLICT]
    formatted = "\n".join(JsonFormatter().format(record) for record in records)
    for private_value in (gift["id"], gift["name"], events[0][0], viewer_id, owner_id,
                          "viewer@example.com", "owner@example.com"):
        assert private_value not in formatted
    assert all(record.route.endswith("/<gift_id>/reservation") for record in records)


def test_cancellation_and_deletion_leave_no_history_or_notification(reservation_context) -> None:
    app, users, events, gift = reservation_context
    owner, owner_csrf = users["owner"]
    viewer, viewer_csrf = users["viewer"]
    other, other_csrf = users["other"]
    path = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"
    with Session(app.extensions["database"]) as database:
        messages_before = list(database.scalars(select(EmailMessage.id)))

    assert mutate(viewer, app, viewer_csrf, path).status_code == HTTPStatus.CREATED
    edited = mutate(owner, app, owner_csrf, f"/api/wishlist/gifts/{gift['id']}", method="PATCH", body={
        "name": "Revised gift", "description": "Revised description", "price": "12.50",
        "currency": "PLN", "link": "https://example.com/gift",
    })
    assert edited.status_code == HTTPStatus.OK
    assert viewer.get(wishlist_path(events[0])).json["gifts"][0]["reservation"] == "mine"
    assert mutate(viewer, app, viewer_csrf, path, method="DELETE").status_code == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert not list(database.scalars(select(GiftReservation)))
    assert mutate(other, app, other_csrf, path).status_code == HTTPStatus.CREATED
    deleted = mutate(owner, app, owner_csrf, f"/api/wishlist/gifts/{gift['id']}", method="DELETE")
    assert deleted.status_code == HTTPStatus.OK
    assert set(deleted.json) == {"code", "order_version"}
    with Session(app.extensions["database"]) as database:
        assert not list(database.scalars(select(GiftReservation)))
        assert list(database.scalars(select(EmailMessage.id))) == messages_before


@pytest.mark.parametrize("event_state", ["archive", "cancel"])
def test_read_only_events_allow_reservation_actions(reservation_context, event_state: str) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    event_id, _ = events[0]
    assert mutate(admin, app, admin_csrf, f"/api/events/{event_id}/{event_state}").status_code == HTTPStatus.OK
    path = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"
    assert mutate(viewer, app, csrf, path).status_code == HTTPStatus.CREATED
    assert mutate(viewer, app, csrf, path, method="DELETE").status_code == HTTPStatus.OK


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_claim_release_preserves_until_final_path_and_does_not_restore(reservation_context, role: str) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    action = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"
    assert mutate(viewer, app, csrf, action).status_code == HTTPStatus.CREATED
    tokens = [
        admin.get(f"/api/events/{event_id}/invite-link").json["link"].split("#token=", 1)[1]
        for event_id, _ in events
    ]
    for index, (event_id, entries) in enumerate(events):
        release = f"/api/events/{event_id}/participants/{entries[role]}/claim"
        assert mutate(admin, app, admin_csrf, release, method="DELETE").status_code == HTTPStatus.OK
        with Session(app.extensions["database"]) as database:
            assert (database.get(GiftReservation, gift["id"]) is not None) == (index == 0)
    for (event_id, entries), token in zip(events, tokens, strict=True):
        client, role_csrf = users[role]
        assert mutate(client, app, role_csrf, f"/api/events/{event_id}/claim", body={
            "participant_id": entries[role], "token": token,
        }).status_code == HTTPStatus.OK
    assert viewer.get(wishlist_path(events[0])).json["gifts"][0]["reservation"] == "available"


@pytest.mark.parametrize("event_state", ["archive", "cancel"])
def test_read_only_path_preserves_reservation_when_other_event_deleted(reservation_context, event_state: str) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    path = wishlist_path(events[1])
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.CREATED
    preserved_event = events[1][0]
    assert mutate(admin, app, admin_csrf, f"/api/events/{preserved_event}/{event_state}").status_code == HTTPStatus.OK
    before = admin.get(f"/api/events/{preserved_event}").json
    assert mutate(admin, app, admin_csrf, f"/api/events/{events[0][0]}", method="DELETE").status_code == HTTPStatus.OK
    assert viewer.get(path).json["gifts"][0]["reservation"] == "mine"
    assert admin.get(f"/api/events/{preserved_event}").json == before
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation", method="DELETE").status_code == HTTPStatus.OK
    assert admin.get(f"/api/events/{preserved_event}").json == before


def test_event_deletion_and_unclaimed_removal_release_only_on_final_path(reservation_context) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    action = f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation"
    assert mutate(viewer, app, csrf, action).status_code == HTTPStatus.CREATED
    event_id = events[0][0]
    unclaimed = mutate(admin, app, admin_csrf, f"/api/events/{event_id}/participants", body={"name": "Unclaimed"})
    assert mutate(admin, app, admin_csrf, f"/api/events/{event_id}/participants/{unclaimed.json['participant']['id']}",
                  method="DELETE").status_code == HTTPStatus.OK
    assert mutate(admin, app, admin_csrf, f"/api/events/{event_id}", method="DELETE").status_code == HTTPStatus.OK
    assert viewer.get(wishlist_path(events[1])).json["gifts"][0]["reservation"] == "mine"
    assert mutate(admin, app, admin_csrf, f"/api/events/{events[1][0]}", method="DELETE").status_code == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift["id"]) is None


def test_revoking_one_owner_does_not_remove_other_accessible_reservations(reservation_context) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    other, other_csrf = users["other"]
    other_gift = mutate(other, app, other_csrf, "/api/wishlist/gifts", body={"name": "Other gift"}).json["gift"]
    for owner, gift_id in (("owner", gift["id"]), ("other", other_gift["id"])):
        assert mutate(viewer, app, csrf, f"{wishlist_path(events[0], owner)}/gifts/{gift_id}/reservation").status_code == HTTPStatus.CREATED
    for event_id, entries in events:
        assert mutate(admin, app, admin_csrf, f"/api/events/{event_id}/participants/{entries['owner']}/claim",
                      method="DELETE").status_code == HTTPStatus.OK
    assert viewer.get(wishlist_path(events[1], "other")).json["gifts"][0]["reservation"] == "mine"
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift["id"]) is None


def test_cleanup_failure_rolls_back_claim_removal(reservation_context, monkeypatch) -> None:
    app, users, events, gift = reservation_context
    admin, admin_csrf = users["admin"]
    viewer, csrf = users["viewer"]
    path = wishlist_path(events[0])
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.CREATED

    def fail_cleanup(database, affected_user_ids):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(event_services.wishlist_services, "remove_inaccessible_reservations", fail_cleanup)
    event_id, entries = events[0]
    response = mutate(admin, app, admin_csrf, f"/api/events/{event_id}/participants/{entries['owner']}/claim",
                      method="DELETE")
    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert viewer.get(path).json["gifts"][0]["reservation"] == "mine"


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_account_deletion_removes_affected_reservation(reservation_context, role: str) -> None:
    app, users, events, gift = reservation_context
    viewer, csrf = users["viewer"]
    assert mutate(viewer, app, csrf, f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.CREATED
    client, role_csrf = users[role]
    assert mutate(client, app, role_csrf, "/api/auth/account", method="DELETE", body={
        "current_password": "correct horse battery staple",
    }).status_code == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift["id"]) is None


def test_ledger_reapplication_removes_reservations_and_is_idempotent(reservation_context) -> None:
    app, users, events, gift = reservation_context
    viewer, csrf = users["viewer"]
    assert mutate(viewer, app, csrf, f"{wishlist_path(events[0])}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.CREATED
    with Session(app.extensions["database"]) as database:
        viewer_id = database.scalar(select(User.id).where(User.email == "viewer@example.com"))
        assert viewer_id is not None
    with Session(app.extensions["database"]) as database, database.begin():
        database.add(AccountDeletionRecord(user_id=viewer_id, deleted_at=datetime.now(timezone.utc)))
        database.flush()
        assert reapply_account_deletions(database) == 1
        assert reapply_account_deletions(database) == 1
        assert database.get(GiftReservation, gift["id"]) is None


def test_reservation_api_available_without_test_mode(reservation_context) -> None:
    app, users, events, gift = reservation_context
    viewer, csrf = users["viewer"]
    app.config["TESTING"] = False
    path = wishlist_path(events[0])
    assert viewer.get(path).json["gifts"][0]["reservation"] == "available"
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.CREATED
