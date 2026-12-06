from http import HTTPStatus

import pytest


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
    account_app.config["RESERVATIONS_TEST_MODE"] = True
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
    assert set(other_gift) == set(gift) | {"reservation"}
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


def test_reservation_api_disabled_outside_test_mode(reservation_context) -> None:
    app, users, events, gift = reservation_context
    viewer, csrf = users["viewer"]
    app.config["RESERVATIONS_TEST_MODE"] = False
    path = wishlist_path(events[0])
    assert "reservation" not in viewer.get(path).json["gifts"][0]
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.NOT_FOUND
    app.config.update(RESERVATIONS_TEST_MODE=True, TESTING=False)
    assert mutate(viewer, app, csrf, f"{path}/gifts/{gift['id']}/reservation").status_code == HTTPStatus.NOT_FOUND
