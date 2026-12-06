from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http import HTTPStatus
from threading import Barrier
from time import monotonic
from time import sleep
from uuid import uuid4

from alembic import command
import pytest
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
from givvi.wishlists.services import lock_reservation_access
from givvi.wishlists.services import RESERVATION_LOCK_KEY
from givvi.wishlists.services import RESERVATION_LOCK_NAMESPACE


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
    app.config["RESERVATIONS_TEST_MODE"] = True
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
