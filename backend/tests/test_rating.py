"""Sender rider rating: DELIVERED only, one per delivery, aggregate.

Rating table/endpoint landed in slice 8 (migration 0014); this covers
the create-or-update semantics and the rider aggregate exposed on the
rating response, tracking rider view and GET /riders/me.
"""

from collections.abc import Generator
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.jobs.comms import (
    CommsError,
    get_own_rating,
    rate_delivery,
    rider_rating_aggregate,
)
from app.modules.jobs.models import DeliveryRating
from app.modules.riders.models import RiderProfile, RiderVehicle

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
_seq = 0


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            RiderProfile.__table__,
            RiderVehicle.__table__,
            DeliveryTask.__table__,
            CourierQuote.__table__,
            CourierOrder.__table__,
            DeliveryRating.__table__,
        ],
    )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _user(db: Session) -> User:
    global _seq
    _seq += 1
    user = User(
        id=uuid4(), phone_e164=f"+23324130{_seq:04d}", status="ACTIVE",
        created_at=NOW, updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _rider(db: Session) -> RiderProfile:
    rider = RiderProfile(
        id=uuid4(), user_id=_user(db).id, first_name="Kojo",
        last_name="Mensah", date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001", status="APPROVED",
        created_at=NOW, updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    return rider


def _delivery(
    db: Session, rider: RiderProfile, *, status: str = "DELIVERED"
) -> tuple[User, DeliveryTask]:
    sender = _user(db)
    order_id, task_id = uuid4(), uuid4()
    task = DeliveryTask(
        id=task_id, source_type="COURIER", source_id=order_id,
        status=status, assigned_rider_id=rider.id,
        delivered_at=NOW if status == "DELIVERED" else None,
        created_at=NOW, updated_at=NOW,
    )
    order = CourierOrder(
        id=order_id, reference=f"YKP-{uuid4().hex[:6].upper()}",
        customer_user_id=sender.id, quote_id=uuid4(),
        delivery_task_id=task_id, status=status,
        payment_method="COD_CASH", payment_state="COLLECTED",
        delivery_fee_pesewas=1600, total_collectable_pesewas=1600,
        pickup_code_hash="x" * 64, delivery_pin_hash="y" * 64,
        codes_generated_at=NOW, confirmed_at=NOW,
        created_at=NOW, updated_at=NOW,
    )
    db.add_all([task, order])
    db.flush()
    return sender, task


def test_rating_only_after_delivered(db: Session) -> None:
    rider = _rider(db)
    for status in ("EN_ROUTE", "RETURNED", "CANCELLED_BY_SENDER"):
        sender, task = _delivery(db, rider, status=status)
        with pytest.raises(CommsError):
            rate_delivery(db, task_id=task.id, user=sender, stars=5, now=NOW)
    sender, task = _delivery(db, rider)
    rating = rate_delivery(
        db, task_id=task.id, user=sender, stars=5, comment=" Fast ", now=NOW
    )
    assert rating.rider_id == rider.id
    assert rating.comment == "Fast"


def test_rerating_updates_same_row(db: Session) -> None:
    rider = _rider(db)
    sender, task = _delivery(db, rider)
    first = rate_delivery(db, task_id=task.id, user=sender, stars=2, now=NOW)
    again = rate_delivery(
        db, task_id=task.id, user=sender, stars=4, comment=None, now=NOW
    )
    assert again.id == first.id
    assert again.stars == 4
    assert len(db.scalars(select(DeliveryRating)).all()) == 1
    assert get_own_rating(db, task_id=task.id, user=sender).stars == 4


def test_only_sender_can_rate_and_stars_range(db: Session) -> None:
    rider = _rider(db)
    sender, task = _delivery(db, rider)
    rider_user = db.get(User, rider.user_id)
    with pytest.raises(CommsError):
        rate_delivery(db, task_id=task.id, user=rider_user, stars=5, now=NOW)
    with pytest.raises(CommsError):  # stranger: not-found, no leak
        rate_delivery(db, task_id=task.id, user=_user(db), stars=5, now=NOW)
    for stars in (0, 6):
        with pytest.raises(CommsError):
            rate_delivery(db, task_id=task.id, user=sender, stars=stars, now=NOW)


def test_rider_aggregate(db: Session) -> None:
    rider = _rider(db)
    assert rider_rating_aggregate(db, rider.id) == (None, 0)
    assert rider_rating_aggregate(db, None) == (None, 0)
    for stars in (5, 4, 4):
        sender, task = _delivery(db, rider)
        rate_delivery(db, task_id=task.id, user=sender, stars=stars, now=NOW)
    assert rider_rating_aggregate(db, rider.id) == (4.33, 3)
    # Updating a rating moves the average, never the count.
    sender, task = _delivery(db, rider)
    rate_delivery(db, task_id=task.id, user=sender, stars=1, now=NOW)
    rate_delivery(db, task_id=task.id, user=sender, stars=5, now=NOW)
    assert rider_rating_aggregate(db, rider.id) == (4.5, 4)


def test_rating_api_and_rider_me_aggregate(
    db: Session, client: TestClient
) -> None:
    rider = _rider(db)
    sender, task = _delivery(db, rider)
    app.dependency_overrides[get_current_user] = lambda: sender
    url = f"/api/v1/deliveries/{task.id}/rating"
    assert client.get(url).json() is None
    created = client.post(url, json={"stars": 5, "comment": "Great"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["stars"] == 5
    assert body["rider_rating_average"] == 5.0
    assert body["rider_rating_count"] == 1
    updated = client.post(url, json={"stars": 3})
    assert updated.json()["id"] == body["id"]
    assert updated.json()["rider_rating_average"] == 3.0
    assert client.get(url).json()["stars"] == 3
    assert client.post(url, json={"stars": 9}).status_code == 422

    rider_user = db.get(User, rider.user_id)
    app.dependency_overrides[get_current_user] = lambda: rider_user
    me = client.get("/api/v1/riders/me")
    assert me.status_code == 200, me.text
    assert me.json()["rating_average"] == 3.0
    assert me.json()["rating_count"] == 1
