"""Dispatch: eligibility, rings, sequential offers, accept races (slice 4).

Decision D5: sequential offers, 25s expiry, rings 2/4/7 km, 10-minute
no-rider expiry. SQLite path (haversine fallback); the PostGIS path is
covered by test_dispatch_postgres.py in the Postgres CI lane.
"""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import create_delivery_task, transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability, RiderLocation
from app.modules.dispatch.service import (
    DispatchConfig,
    OfferExpired,
    OfferTaken,
    RiderNotEligible,
    accept_offer,
    decline_offer,
    eligibility_diagnostics,
    ensure_offer,
    record_location,
    release_assignment,
    set_availability,
    sweep,
)
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.riders.models import RiderProfile, RiderVehicle

NOW = datetime(2026, 12, 23, tzinfo=UTC)
CONFIG = DispatchConfig()
PICKUP_LAT, PICKUP_LNG = 5.6037, -0.1870  # Osu, Accra
_phone_seq = 0


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        RiderProfile.__table__,
        RiderVehicle.__table__,
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        RiderAvailability.__table__,
        RiderLocation.__table__,
        DispatchOffer.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _rider(
    db: Session,
    *,
    status: str = "APPROVED",
    online: bool = True,
    km_north: float = 1.0,
    location_age_seconds: int = 5,
    vehicle: bool = True,
    vehicle_active: bool = True,
    idle_since: datetime | None = None,
    accuracy_m: int | None = 20,
) -> RiderProfile:
    global _phone_seq
    _phone_seq += 1
    user = User(
        id=uuid4(),
        phone_e164=f"+23324000{_phone_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    rider = RiderProfile(
        id=uuid4(),
        user_id=user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add_all([user, rider])
    if vehicle:
        db.add(
            RiderVehicle(
                id=uuid4(),
                rider_id=rider.id,
                vehicle_type="MOTORCYCLE",
                make="Honda",
                model="XR150",
                colour="Red",
                registration_number=f"GR-{_phone_seq:04d}-26",
                is_active=vehicle_active,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    db.add(
        RiderAvailability(
            rider_id=rider.id,
            is_online=online,
            online_since=NOW - timedelta(minutes=30) if online else None,
            idle_since=idle_since or (NOW - timedelta(minutes=10)),
            last_latitude=Decimal(str(PICKUP_LAT + km_north * 0.009)),
            last_longitude=Decimal(str(PICKUP_LNG)),
            last_location_at=NOW - timedelta(seconds=location_age_seconds),
            last_accuracy_m=accuracy_m,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    db.commit()
    return rider


def _searching_task(db: Session, *, started_at: datetime = NOW) -> DeliveryTask:
    task = create_delivery_task(
        db,
        source_type="COURIER",
        pickup_address_text="12 Oxford Street, Osu",
        pickup_latitude=Decimal(str(PICKUP_LAT)),
        pickup_longitude=Decimal(str(PICKUP_LNG)),
        dropoff_address_text="Airport City",
        dropoff_latitude=Decimal("5.6052"),
        dropoff_longitude=Decimal("-0.1869"),
        now=started_at,
    )
    transition(
        db, task, DeliveryStatus.SEARCHING, actor_type=ActorType.SENDER, now=started_at
    )
    db.commit()
    return task


def _offers(db: Session, task: DeliveryTask) -> list[DispatchOffer]:
    return list(
        db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.task_id == task.id)
            .order_by(DispatchOffer.offered_at, DispatchOffer.created_at)
        ).all()
    )


# --- Offer creation, rings, ranking ---


def test_offer_goes_to_nearest_eligible_rider_in_first_ring(db: Session) -> None:
    far = _rider(db, km_north=1.5)
    near = _rider(db, km_north=0.5)
    task = _searching_task(db)

    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    db.commit()

    assert offer is not None
    assert offer.rider_id == near.id
    assert offer.rider_id != far.id
    assert offer.ring_m == 2000
    assert offer.expires_at.replace(tzinfo=UTC) == NOW + timedelta(seconds=25)
    # Idempotent while live: a second sweep returns the same offer.
    again = ensure_offer(db, task, config=CONFIG, now=NOW + timedelta(seconds=5))
    assert again is not None and again.id == offer.id
    assert len(_offers(db, task)) == 1


def test_rings_widen_by_availability(db: Session) -> None:
    mid = _rider(db, km_north=3.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None and offer.rider_id == mid.id and offer.ring_m == 4000
    db.commit()

    far_task = _searching_task(db)
    far = _rider(db, km_north=6.0)
    # The 3 km rider holds a live offer, so the 6 km rider is next ring.
    offer2 = ensure_offer(db, far_task, config=CONFIG, now=NOW)
    assert offer2 is not None and offer2.rider_id == far.id and offer2.ring_m == 7000


def test_rider_beyond_outer_ring_is_never_offered(db: Session) -> None:
    _rider(db, km_north=8.0)
    task = _searching_task(db)
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is None
    assert _offers(db, task) == []


def test_fairness_tiebreak_prefers_longest_idle(db: Session) -> None:
    _rider(db, km_north=1.0, idle_since=NOW - timedelta(minutes=2))
    idle_longer = _rider(db, km_north=1.1, idle_since=NOW - timedelta(minutes=40))
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None and offer.rider_id == idle_longer.id


# --- Eligibility exclusions ---


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "PENDING"},
        {"status": "SUSPENDED"},
        {"status": "REJECTED"},
        {"online": False},
        {"location_age_seconds": 61},
        {"vehicle": False},
        {"vehicle_active": False},
    ],
)
def test_ineligible_riders_are_not_offered(db: Session, kwargs: dict) -> None:
    _rider(db, **kwargs)
    task = _searching_task(db)
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is None


def test_location_freshness_boundary(db: Session) -> None:
    _rider(db, location_age_seconds=60)
    task = _searching_task(db)
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is not None


def test_rider_with_active_delivery_is_not_offered(db: Session) -> None:
    busy = _rider(db, km_north=0.5)
    first = _searching_task(db)
    offer = ensure_offer(db, first, config=CONFIG, now=NOW)
    assert offer is not None
    accept_offer(db, offer_id=offer.id, rider=busy, config=CONFIG, now=NOW)
    db.commit()

    second = _searching_task(db)
    assert ensure_offer(db, second, config=CONFIG, now=NOW) is None


def test_rider_holding_live_offer_is_skipped_for_other_tasks(db: Session) -> None:
    holder = _rider(db, km_north=0.5)
    other = _rider(db, km_north=1.0)
    first = _searching_task(db)
    ensure_offer(db, first, config=CONFIG, now=NOW)
    db.commit()

    second = _searching_task(db)
    offer = ensure_offer(db, second, config=CONFIG, now=NOW)
    assert offer is not None and offer.rider_id == other.id
    assert offer.rider_id != holder.id


# --- Decline / expiry cascade ---


def test_decline_cascades_to_next_rider_and_never_reoffers(db: Session) -> None:
    first_rider = _rider(db, km_north=0.5)
    second_rider = _rider(db, km_north=3.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None and offer.rider_id == first_rider.id
    db.commit()

    declined, next_offer = decline_offer(
        db, offer_id=offer.id, rider=first_rider, reason="Too far", config=CONFIG, now=NOW
    )
    db.commit()
    assert declined.status == "DECLINED"
    assert next_offer is not None
    assert next_offer.rider_id == second_rider.id
    assert next_offer.ring_m == 4000

    decline_offer(db, offer_id=next_offer.id, rider=second_rider, config=CONFIG, now=NOW)
    db.commit()
    # Both declined: nobody is re-offered this task.
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is None
    assert [o.status for o in _offers(db, task)] == ["DECLINED", "DECLINED"]


def test_offer_expiry_cascades_via_sweep(db: Session) -> None:
    first_rider = _rider(db, km_north=0.5)
    second_rider = _rider(db, km_north=1.0)
    task = _searching_task(db)
    ensure_offer(db, task, config=CONFIG, now=NOW)
    db.commit()

    counts = sweep(db, config=CONFIG, now=NOW + timedelta(seconds=26))
    db.commit()
    assert counts["offered"] == 1
    offers = _offers(db, task)
    assert [o.status for o in offers] == ["EXPIRED", "OFFERED"]
    assert offers[0].rider_id == first_rider.id
    assert offers[1].rider_id == second_rider.id


def test_going_offline_cancels_live_offer_and_cascades(db: Session) -> None:
    first_rider = _rider(db, km_north=0.5)
    second_rider = _rider(db, km_north=1.0)
    task = _searching_task(db)
    ensure_offer(db, task, config=CONFIG, now=NOW)
    db.commit()

    set_availability(db, rider=first_rider, is_online=False, config=CONFIG, now=NOW)
    db.commit()
    offers = _offers(db, task)
    assert [o.status for o in offers] == ["CANCELLED", "OFFERED"]
    assert offers[1].rider_id == second_rider.id


# --- Accept ---


def test_accept_assigns_task_and_records_event(db: Session) -> None:
    rider = _rider(db)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None
    db.commit()

    accepted, assigned = accept_offer(
        db, offer_id=offer.id, rider=rider, config=CONFIG, now=NOW
    )
    db.commit()
    assert accepted.status == "ACCEPTED"
    assert assigned.status == DeliveryStatus.ASSIGNED.value
    assert assigned.assigned_rider_id == rider.id
    events = db.scalars(
        select(DeliveryEvent).where(DeliveryEvent.task_id == task.id)
    ).all()
    assert [e.to_status for e in events] == ["DRAFT_QUOTE", "SEARCHING", "ASSIGNED"]
    availability = db.get(RiderAvailability, rider.id)
    assert availability is not None and availability.idle_since is None


def test_accept_expired_offer_cascades_and_raises(db: Session) -> None:
    first_rider = _rider(db, km_north=0.5)
    second_rider = _rider(db, km_north=1.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None
    db.commit()

    with pytest.raises(OfferExpired):
        accept_offer(
            db,
            offer_id=offer.id,
            rider=first_rider,
            config=CONFIG,
            now=NOW + timedelta(seconds=26),
        )
    db.commit()  # persist_changes path: expiry + cascade survive the 409
    offers = _offers(db, task)
    assert [o.status for o in offers] == ["EXPIRED", "OFFERED"]
    assert offers[1].rider_id == second_rider.id


def test_accept_after_task_taken_loses_race(db: Session) -> None:
    rider = _rider(db, km_north=0.5)
    winner = _rider(db, km_north=1.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None
    db.commit()
    # Another path assigned the task first (race the CAS must lose).
    transition(
        db,
        task,
        DeliveryStatus.ASSIGNED,
        actor_type=ActorType.RIDER,
        actor_rider_id=winner.id,
        assigned_rider_id=winner.id,
        now=NOW,
    )
    db.commit()

    with pytest.raises(OfferTaken):
        accept_offer(db, offer_id=offer.id, rider=rider, config=CONFIG, now=NOW)
    db.commit()
    assert _offers(db, task)[0].status == "CANCELLED"
    db.refresh(task)
    assert task.assigned_rider_id == winner.id


def test_one_active_delivery_per_rider_enforced(db: Session) -> None:
    rider = _rider(db)
    first = _searching_task(db)
    offer = ensure_offer(db, first, config=CONFIG, now=NOW)
    assert offer is not None
    accept_offer(db, offer_id=offer.id, rider=rider, config=CONFIG, now=NOW)
    db.commit()

    # A stale/manual offer for a second task cannot be accepted while busy.
    second = _searching_task(db)
    stale = DispatchOffer(
        id=uuid4(),
        task_id=second.id,
        rider_id=rider.id,
        status="OFFERED",
        ring_m=2000,
        distance_m=900,
        offered_at=NOW,
        expires_at=NOW + timedelta(seconds=25),
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(stale)
    db.commit()
    with pytest.raises(RiderNotEligible):
        accept_offer(db, offer_id=stale.id, rider=rider, config=CONFIG, now=NOW)
    db.rollback()

    # And the database index itself rejects a second active assignment.
    with pytest.raises(IntegrityError):
        transition(
            db,
            second,
            DeliveryStatus.ASSIGNED,
            actor_type=ActorType.RIDER,
            actor_rider_id=rider.id,
            assigned_rider_id=rider.id,
            now=NOW,
        )
        db.commit()
    db.rollback()


def test_only_offered_rider_can_accept_or_decline(db: Session) -> None:
    rider = _rider(db, km_north=0.5)
    stranger = _rider(db, km_north=1.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None
    db.commit()
    with pytest.raises(Exception) as excinfo:
        accept_offer(db, offer_id=offer.id, rider=stranger, config=CONFIG, now=NOW)
    assert getattr(excinfo.value, "code", None) == "OFFER_NOT_FOUND"
    assert rider.id != stranger.id


# --- No-rider expiry, reassignment, sweep hygiene ---


def test_no_rider_expiry_after_ten_minutes(db: Session) -> None:
    task = _searching_task(db)
    counts = sweep(db, config=CONFIG, now=NOW + timedelta(minutes=9, seconds=59))
    db.commit()
    assert counts["waiting"] == 1
    db.refresh(task)
    assert task.status == DeliveryStatus.SEARCHING.value

    counts = sweep(db, config=CONFIG, now=NOW + timedelta(minutes=10))
    db.commit()
    assert counts["expired_no_rider"] == 1
    db.refresh(task)
    assert task.status == DeliveryStatus.EXPIRED_NO_RIDER.value
    events = db.scalars(
        select(DeliveryEvent).where(DeliveryEvent.task_id == task.id)
    ).all()
    assert events[-1].to_status == "EXPIRED_NO_RIDER"
    assert events[-1].actor_type == "SYSTEM"


def test_release_assignment_reassigns_and_excludes_cancelling_rider(
    db: Session,
) -> None:
    first_rider = _rider(db, km_north=0.5)
    second_rider = _rider(db, km_north=1.0)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None
    accept_offer(db, offer_id=offer.id, rider=first_rider, config=CONFIG, now=NOW)
    db.commit()

    next_offer = release_assignment(
        db,
        task=task,
        rider=first_rider,
        reason="Bike problem",
        config=CONFIG,
        now=NOW + timedelta(seconds=30),
    )
    db.commit()
    db.refresh(task)
    assert task.status == DeliveryStatus.SEARCHING.value
    assert task.assigned_rider_id is None
    assert next_offer is not None and next_offer.rider_id == second_rider.id


def test_sweep_cancels_offers_on_tasks_that_left_searching(db: Session) -> None:
    _rider(db)
    task = _searching_task(db)
    ensure_offer(db, task, config=CONFIG, now=NOW)
    db.commit()
    transition(
        db,
        task,
        DeliveryStatus.CANCELLED_BY_SENDER,
        actor_type=ActorType.SENDER,
        now=NOW,
    )
    db.commit()

    counts = sweep(db, config=CONFIG, now=NOW)
    db.commit()
    assert counts["cancelled"] == 1
    assert _offers(db, task)[0].status == "CANCELLED"


# --- Availability / location ingestion ---


def test_location_history_is_throttled(db: Session) -> None:
    rider = _rider(db)
    for offset in (0, 10, 29):
        record_location(
            db,
            rider=rider,
            latitude=PICKUP_LAT,
            longitude=PICKUP_LNG,
            config=CONFIG,
            now=NOW + timedelta(seconds=offset),
        )
    db.commit()
    history = db.scalars(
        select(RiderLocation).where(RiderLocation.rider_id == rider.id)
    ).all()
    assert len(history) == 1

    record_location(
        db,
        rider=rider,
        latitude=PICKUP_LAT,
        longitude=PICKUP_LNG,
        config=CONFIG,
        now=NOW + timedelta(seconds=31),
    )
    db.commit()
    history = db.scalars(
        select(RiderLocation).where(RiderLocation.rider_id == rider.id)
    ).all()
    assert len(history) == 2
    availability = db.get(RiderAvailability, rider.id)
    assert availability is not None
    assert availability.last_location_at.replace(tzinfo=UTC) == NOW + timedelta(
        seconds=31
    )


# --- API surface ---


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_dispatch_api_flow(client: TestClient, db: Session) -> None:
    rider = _rider(db, online=False)
    user = db.get(User, rider.user_id)
    assert user is not None
    app.dependency_overrides[get_current_user] = lambda: user

    response = client.put("/api/v1/riders/me/availability", json={"is_online": True})
    assert response.status_code == 200, response.text
    assert response.json()["is_online"] is True

    response = client.post(
        "/api/v1/riders/me/location",
        json={"latitude": PICKUP_LAT + 0.0045, "longitude": PICKUP_LNG},
    )
    assert response.status_code == 200, response.text

    task = _searching_task(db, started_at=datetime.now(UTC))
    counts = sweep(db, config=CONFIG)
    db.commit()
    assert counts["offered"] == 1

    response = client.get("/api/v1/riders/me/offers")
    assert response.status_code == 200, response.text
    offers = response.json()
    assert len(offers) == 1
    assert offers[0]["task_id"] == str(task.id)
    assert offers[0]["ring_m"] == 2000
    # Offer card hides full addresses/phones (design §3).
    assert "pickup_address" not in offers[0]

    response = client.post(f"/api/v1/dispatch/offers/{offers[0]['id']}/accept")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ACCEPTED"
    db.refresh(task)
    assert task.status == DeliveryStatus.ASSIGNED.value
    assert task.assigned_rider_id == rider.id


# --- Re-offer after expiry + diagnostics + triggers (2026-12-26) ---


def _freshen(db: Session, rider: RiderProfile, at: datetime) -> None:
    avail = db.get(RiderAvailability, rider.id)
    avail.last_location_at = at
    db.commit()


def test_expired_offer_reoffers_same_rider_after_cooldown(db: Session) -> None:
    rider = _rider(db, km_north=0.5)
    task = _searching_task(db)
    offer = ensure_offer(db, task, config=CONFIG, now=NOW)
    assert offer is not None and offer.rider_id == rider.id
    db.commit()
    # Expire it (25s life), still inside 60s cooldown: no re-offer.
    at = NOW + timedelta(seconds=26)
    _freshen(db, rider, at)
    assert ensure_offer(db, task, config=CONFIG, now=at) is None
    db.commit()
    # Cooldown passed (expiry + 60s): same rider re-offered.
    at = NOW + timedelta(seconds=86)
    _freshen(db, rider, at)
    reoffer = ensure_offer(db, task, config=CONFIG, now=at)
    db.commit()
    assert reoffer is not None and reoffer.rider_id == rider.id
    assert [o.status for o in _offers(db, task)] == ["EXPIRED", "OFFERED"]


def test_fresh_rider_preferred_over_reoffer(db: Session) -> None:
    first = _rider(db, km_north=0.5)
    task = _searching_task(db)
    ensure_offer(db, task, config=CONFIG, now=NOW)
    db.commit()
    at = NOW + timedelta(seconds=90)
    _freshen(db, first, at)
    fresh = _rider(db, km_north=3.0)
    _freshen(db, fresh, at)
    offer = ensure_offer(db, task, config=CONFIG, now=at)
    db.commit()
    assert offer is not None and offer.rider_id == fresh.id


def test_location_post_triggers_offer_without_sweep(db: Session) -> None:
    rider = _rider(db, km_north=0.5, location_age_seconds=300)
    task = _searching_task(db)
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is None
    db.commit()
    record_location(
        db, rider=rider, latitude=PICKUP_LAT + 0.0045,
        longitude=PICKUP_LNG, config=CONFIG, now=NOW,
    )
    db.commit()
    offers = _offers(db, task)
    assert len(offers) == 1 and offers[0].status == "OFFERED"
    assert offers[0].rider_id == rider.id


def test_going_online_triggers_offer_without_sweep(db: Session) -> None:
    rider = _rider(db, km_north=0.5, online=False)
    task = _searching_task(db)
    assert ensure_offer(db, task, config=CONFIG, now=NOW) is None
    db.commit()
    set_availability(db, rider=rider, is_online=True, config=CONFIG, now=NOW)
    db.commit()
    offers = _offers(db, task)
    assert len(offers) == 1 and offers[0].rider_id == rider.id


def test_eligibility_diagnostics_names_each_blocking_reason(db: Session) -> None:
    stale = _rider(db, km_north=0.5, location_age_seconds=112)
    offline = _rider(db, km_north=0.5, online=False)
    far = _rider(db, km_north=20.0)
    vague = _rider(db, km_north=0.5, accuracy_m=2500)
    ok = _rider(db, km_north=0.5)
    task = _searching_task(db)
    rows = {r["rider_id"]: r for r in eligibility_diagnostics(
        db, task, config=CONFIG, now=NOW)}
    assert rows[ok.id]["eligible"] is True
    assert rows[ok.id]["reasons"] == []
    assert any("stale" in x for x in rows[stale.id]["reasons"])
    assert rows[stale.id]["location_age_seconds"] == 112
    assert "Offline" in rows[offline.id]["reasons"]
    assert any("Too far" in x for x in rows[far.id]["reasons"])
    assert rows[far.id]["distance_to_pickup_m"] > 7000
    assert rows[vague.id]["location_accuracy_m"] == 2500
    assert any("accuracy" in x for x in rows[vague.id]["reasons"])
    assert rows[ok.id]["location_accuracy_m"] == 20
