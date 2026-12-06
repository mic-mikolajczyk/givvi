from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http import HTTPStatus
from threading import Barrier
from threading import Event as ThreadEvent
from threading import Lock
from time import monotonic
from time import sleep
from uuid import uuid4

from alembic import command
import pytest
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import inspect
from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from givvi.models import Event
from givvi.models import EventParticipant
from givvi.models import Gift
from givvi.models import GiftReservation
from givvi.models import User
from givvi.models import Wishlist
from givvi.wishlists.services import lock_reservation_access
from givvi.wishlists.services import RESERVATION_LOCK_KEY
from givvi.wishlists.services import RESERVATION_LOCK_NAMESPACE

COMPETING_WISHLIST_OPERATIONS = 2


def register(client, app, email: str) -> str:
    csrf = client.get("/api/auth/csrf").json["csrf_token"]
    response = client.post("/api/auth/register", json={
        "name": "Member", "email": email, "password": "correct horse battery staple",
    }, headers={"X-CSRF-Token": csrf, "Origin": app.config["APP_ORIGIN"]})
    assert response.status_code == HTTPStatus.CREATED
    return response.json["csrf_token"]


@pytest.mark.integration
def test_competing_reservations_and_gift_deletion(migrated_app) -> None:
    app, _ = migrated_app
    clients = [app.test_client() for _ in range(3)]
    emails = [f"reservation-{uuid4()}@example.com" for _ in clients]
    tokens = [register(client, app, email) for client, email in zip(clients, emails, strict=True)]
    owner, first, second = clients
    created = owner.post("/api/wishlist/gifts", json={"name": "Gift"}, headers={
        "X-CSRF-Token": tokens[0], "Origin": app.config["APP_ORIGIN"],
    })
    gift_id = created.json["gift"]["id"]
    with Session(app.extensions["database"]) as database, database.begin():
        users = []
        for email in emails:
            user = database.scalar(select(User).where(User.email == email))
            assert user is not None
            users.append(user)
        event = Event(admin_id=users[0].id, name="Event", exchange_date=date(2026, 12, 20), time_zone="UTC", currency="EUR")
        database.add(event)
        database.flush()
        entries = [EventParticipant(event_id=event.id, name="Member", user_id=user.id) for user in users]
        database.add_all(entries)
        database.flush()
        path = f"/api/events/{event.id}/participants/{entries[0].id}/wishlist/gifts/{gift_id}/reservation"

    barrier = Barrier(2)

    def reserve(client, csrf: str) -> int:
        barrier.wait(timeout=10)
        return client.post(path, json={}, headers={
            "X-CSRF-Token": csrf, "Origin": app.config["APP_ORIGIN"],
        }).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        with Session(app.extensions["database"]) as holder, holder.begin():
            lock_reservation_access(holder)
            futures = [
                executor.submit(reserve, client, token) for client, token in zip((first, second), tokens[1:], strict=True)
            ]
            deadline = monotonic() + 2
            waiting = 0
            with Session(app.extensions["database"]) as observer:
                while monotonic() < deadline:
                    waiting = observer.scalar(text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = :namespace "
                        "AND objid = :key AND NOT granted"
                    ), {"namespace": RESERVATION_LOCK_NAMESPACE, "key": RESERVATION_LOCK_KEY})
                    if waiting == len(futures):
                        break
                    sleep(0.02)
            assert waiting == len(futures)
        assert sorted(future.result() for future in futures) == [HTTPStatus.CREATED, HTTPStatus.CONFLICT]
    with Session(app.extensions["database"]) as database:
        assert len(list(database.scalars(select(GiftReservation)))) == 1
        existing = database.get(GiftReservation, gift_id)
        assert existing is not None
        reserver_id = existing.reserver_id
    with pytest.raises(IntegrityError):
        with Session(app.extensions["database"]) as database, database.begin():
            database.add(GiftReservation(gift_id=gift_id, reserver_id=reserver_id))
            database.flush()

    removed = owner.delete(f"/api/wishlist/gifts/{gift_id}", headers={
        "X-CSRF-Token": tokens[0], "Origin": app.config["APP_ORIGIN"],
    })
    assert removed.status_code == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift_id) is None


@pytest.mark.integration
def test_reservation_migration_downgrade_and_reserver_cascade(migrated_app) -> None:
    app, config = migrated_app
    client = app.test_client()
    email = f"reservation-{uuid4()}@example.com"
    csrf = register(client, app, email)
    gift_id = client.post("/api/wishlist/gifts", json={"name": "Gift"}, headers={
        "X-CSRF-Token": csrf, "Origin": app.config["APP_ORIGIN"],
    }).json["gift"]["id"]
    reserver_email = f"reserver-{uuid4()}@example.com"
    register(app.test_client(), app, reserver_email)
    with Session(app.extensions["database"]) as database, database.begin():
        user = database.scalar(select(User).where(User.email == reserver_email))
        assert user is not None
        database.add(GiftReservation(gift_id=gift_id, reserver_id=user.id))
        database.flush()
        database.delete(user)
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift_id) is None
        assert database.get(Gift, gift_id) is not None
    with app.extensions["database"].begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)
        command.downgrade(config, "0009_event_linked_outbox")
        assert "gift_reservations" not in inspect(connection).get_table_names()
        command.upgrade(config, "head")
        assert "gift_reservations" in inspect(connection).get_table_names()


@pytest.fixture
def lifecycle_context(migrated_app):
    app, _ = migrated_app
    names = ("admin1", "admin2", "owner", "viewer", "other")
    clients = {name: app.test_client() for name in names}
    emails = {name: f"{name}-{uuid4()}@example.com" for name in names}
    tokens = {name: register(clients[name], app, emails[name]) for name in names}
    gift_id = clients["owner"].post("/api/wishlist/gifts", json={"name": "Gift"}, headers={
        "X-CSRF-Token": tokens["owner"], "Origin": app.config["APP_ORIGIN"],
    }).json["gift"]["id"]
    with Session(app.extensions["database"]) as database, database.begin():
        users = {}
        for name in names:
            user = database.scalar(select(User).where(User.email == emails[name]))
            assert user is not None
            users[name] = user
        events = []
        for admin in ("admin1", "admin2"):
            event = Event(admin_id=users[admin].id, name="Event", exchange_date=date(2026, 12, 20),
                          time_zone="UTC", currency="EUR")
            database.add(event)
            database.flush()
            entries = {
                name: EventParticipant(event_id=event.id, name=name, user_id=users[name].id)
                for name in ("owner", "viewer", "other")
            }
            database.add_all(entries.values())
            database.flush()
            events.append((event.id, {name: entry.id for name, entry in entries.items()}))
        owner_id = users["owner"].id
    return app, clients, tokens, events, gift_id, owner_id


def reservation_path(event: tuple, gift_id: str) -> str:
    event_id, entries = event
    return f"/api/events/{event_id}/participants/{entries['owner']}/wishlist/gifts/{gift_id}/reservation"


def request(client, app, token: str, method: str, path: str, body: dict | None = None) -> int:
    return client.open(path, method=method, json=body or {}, headers={
        "X-CSRF-Token": token, "Origin": app.config["APP_ORIGIN"],
    }).status_code


def run_guarded_race(app, *operations) -> list[int]:
    with ThreadPoolExecutor(max_workers=len(operations)) as executor:
        with Session(app.extensions["database"]) as holder, holder.begin():
            lock_reservation_access(holder)
            futures = [executor.submit(operation) for operation in operations]
            deadline = monotonic() + 2
            waiting = 0
            with Session(app.extensions["database"]) as observer:
                while monotonic() < deadline:
                    waiting = observer.scalar(text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = :namespace "
                        "AND objid = :key AND NOT granted"
                    ), {"namespace": RESERVATION_LOCK_NAMESPACE, "key": RESERVATION_LOCK_KEY})
                    if waiting == len(futures):
                        break
                    sleep(0.02)
            assert waiting == len(futures)
        return [future.result(timeout=10) for future in futures]


@pytest.mark.integration
@pytest.mark.parametrize("role", ["owner", "viewer", "event"])
def test_creation_races_final_access_removal(lifecycle_context, role: str) -> None:
    app, clients, tokens, events, gift_id, _ = lifecycle_context
    event_id, entries = events[0]
    assert request(clients["admin2"], app, tokens["admin2"], "DELETE",
                   f"/api/events/{events[1][0]}") == HTTPStatus.OK
    path = reservation_path(events[0], gift_id)
    removal_path = (f"/api/events/{event_id}" if role == "event" else
                    f"/api/events/{event_id}/participants/{entries[role]}/claim")
    statuses = run_guarded_race(
        app,
        lambda: request(clients["viewer"], app, tokens["viewer"], "POST", path),
        lambda: request(clients["admin1"], app, tokens["admin1"], "DELETE", removal_path),
    )
    assert statuses[0] in (HTTPStatus.CREATED, HTTPStatus.NOT_FOUND)
    assert statuses[1] == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift_id) is None


@pytest.mark.integration
def test_concurrent_removal_of_separate_access_paths(lifecycle_context) -> None:
    app, clients, tokens, events, gift_id, _ = lifecycle_context
    assert request(clients["viewer"], app, tokens["viewer"], "POST",
                   reservation_path(events[0], gift_id)) == HTTPStatus.CREATED
    statuses = run_guarded_race(
        app,
        lambda: request(clients["admin1"], app, tokens["admin1"], "DELETE",
                        f"/api/events/{events[0][0]}/participants/{events[0][1]['owner']}/claim"),
        lambda: request(clients["admin2"], app, tokens["admin2"], "DELETE",
                        f"/api/events/{events[1][0]}/participants/{events[1][1]['viewer']}/claim"),
    )
    assert statuses == [HTTPStatus.OK, HTTPStatus.OK]
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift_id) is None


@pytest.mark.integration
@pytest.mark.parametrize("state", ["archived", "cancelled"])
def test_concurrent_event_deletions_preserve_surviving_read_only_path(lifecycle_context, state: str) -> None:
    app, clients, tokens, events, gift_id, _ = lifecycle_context
    assert request(clients["viewer"], app, tokens["viewer"], "POST",
                   reservation_path(events[0], gift_id)) == HTTPStatus.CREATED
    with Session(app.extensions["database"]) as database, database.begin():
        event = Event(name="Retained event", exchange_date=date(2026, 12, 20), time_zone="UTC", currency="EUR",
                      archived=state == "archived", cancelled=state == "cancelled")
        database.add(event)
        database.flush()
        original_entries = list(database.scalars(select(EventParticipant).where(EventParticipant.event_id == events[0][0])))
        copied_entries = [
            EventParticipant(event_id=event.id, name=entry.name, user_id=entry.user_id) for entry in original_entries
        ]
        database.add_all(copied_entries)
        database.flush()
        third_event = (event.id, {entry.name: entry.id for entry in copied_entries})
    statuses = run_guarded_race(
        app,
        lambda: request(clients["admin1"], app, tokens["admin1"], "DELETE", f"/api/events/{events[0][0]}"),
        lambda: request(clients["admin2"], app, tokens["admin2"], "DELETE", f"/api/events/{events[1][0]}"),
    )
    assert statuses == [HTTPStatus.OK, HTTPStatus.OK]
    path = reservation_path(third_event, gift_id).removesuffix(f"/gifts/{gift_id}/reservation")
    assert clients["viewer"].get(path).json["gifts"][0]["reservation"] == "mine"


@pytest.mark.integration
def test_cancellation_races_competing_reservation(lifecycle_context) -> None:
    app, clients, tokens, events, gift_id, _ = lifecycle_context
    path = reservation_path(events[0], gift_id)
    assert request(clients["viewer"], app, tokens["viewer"], "POST", path) == HTTPStatus.CREATED
    cancelled, created = run_guarded_race(
        app,
        lambda: request(clients["viewer"], app, tokens["viewer"], "DELETE", path),
        lambda: request(clients["other"], app, tokens["other"], "POST", path),
    )
    assert cancelled == HTTPStatus.OK
    assert created in (HTTPStatus.CREATED, HTTPStatus.CONFLICT)
    with Session(app.extensions["database"]) as database:
        reservation = database.get(GiftReservation, gift_id)
        if created == HTTPStatus.CREATED:
            other_id = database.scalar(select(User.id).where(User.email.like("other-%")))
            assert reservation is not None and reservation.reserver_id == other_id
        else:
            assert reservation is None


@pytest.mark.integration
@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_account_deletion_races_reservation(lifecycle_context, role: str) -> None:
    app, clients, tokens, events, gift_id, _ = lifecycle_context
    path = reservation_path(events[0], gift_id)
    created, deleted = run_guarded_race(
        app,
        lambda: request(clients["viewer"], app, tokens["viewer"], "POST", path),
        lambda: request(clients[role], app, tokens[role], "DELETE", "/api/auth/account",
                        {"current_password": "correct horse battery staple"}),
    )
    assert created in (HTTPStatus.CREATED, HTTPStatus.NOT_FOUND, HTTPStatus.UNAUTHORIZED)
    assert deleted == HTTPStatus.OK
    with Session(app.extensions["database"]) as database:
        assert database.get(GiftReservation, gift_id) is None


@pytest.mark.integration
def test_item_deletion_races_reservation(lifecycle_context) -> None:
    app, clients, tokens, events, gift_id, owner_id = lifecycle_context
    engine = app.extensions["database"]
    both_waiting = ThreadEvent()
    mutex = Lock()
    waiting_count = 0

    def observe_locks(_connection, _cursor, statement, _parameters, _context, _executemany):
        nonlocal waiting_count
        if "FROM wishlists" in statement and "FOR UPDATE" in statement:
            with mutex:
                waiting_count += 1
                if waiting_count == COMPETING_WISHLIST_OPERATIONS:
                    both_waiting.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        with Session(engine) as holder, holder.begin():
            holder.scalar(select(Wishlist).where(Wishlist.user_id == owner_id).with_for_update())
            sqlalchemy_event.listen(engine, "before_cursor_execute", observe_locks)
            try:
                created = executor.submit(request, clients["viewer"], app, tokens["viewer"], "POST",
                                          reservation_path(events[0], gift_id))
                deleted = executor.submit(request, clients["owner"], app, tokens["owner"], "DELETE",
                                          f"/api/wishlist/gifts/{gift_id}")
                assert both_waiting.wait(timeout=2)
            finally:
                sqlalchemy_event.remove(engine, "before_cursor_execute", observe_locks)
        assert created.result(timeout=10) in (HTTPStatus.CREATED, HTTPStatus.NOT_FOUND)
        assert deleted.result(timeout=10) == HTTPStatus.OK
    with Session(engine) as database:
        assert database.get(Gift, gift_id) is None
        assert database.get(GiftReservation, gift_id) is None
