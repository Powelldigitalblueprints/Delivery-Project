"""PostGIS dispatch path against real PostgreSQL (slice 4, design §10).

Skipped unless TEST_POSTGRES_URL points at a database already migrated
to head (the Postgres CI lane runs ``alembic upgrade head`` first, which
also proves migration 0010 including CREATE EXTENSION postgis and the
geography generated columns). Verifies generated geography columns
populate and candidate search runs through ST_DWithin/ST_Distance.
"""

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.service import create_delivery_task, transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability
from app.modules.dispatch.service import DispatchConfig, ensure_offer
from app.modules.identity.models import User
from app.modules.riders.models import RiderProfile, RiderVehicle

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="TEST_POSTGRES_URL not set (Postgres CI lane only)"
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)
PICKUP_LAT, PICKUP_LNG = 5.6037, -0.1870


def test_postgis_candidate_search_and_generated_geography() -> None:
    engine = create_engine(POSTGRES_URL)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    suffix = uuid4().hex[:8]
    try:
        with engine.connect() as connection:
            extension = connection.scalar(
                text("SELECT extname FROM pg_extension WHERE extname = 'postgis'")
            )
        assert extension == "postgis"

        user = User(
            id=uuid4(),
            phone_e164=f"+233{int(suffix, 16) % 100_000_000:08d}",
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
            status="APPROVED",
            created_at=NOW,
            updated_at=NOW,
        )
        session.add_all([user, rider])
        session.add(
            RiderVehicle(
                id=uuid4(),
                rider_id=rider.id,
                vehicle_type="MOTORCYCLE",
                make="Honda",
                model="XR150",
                colour="Red",
                registration_number=f"GR-{suffix}-26",
                is_active=True,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            RiderAvailability(
                rider_id=rider.id,
                is_online=True,
                online_since=NOW - timedelta(minutes=30),
                idle_since=NOW - timedelta(minutes=10),
                last_latitude=Decimal(str(PICKUP_LAT + 0.009)),  # ~1 km north
                last_longitude=Decimal(str(PICKUP_LNG)),
                last_location_at=NOW,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        task = create_delivery_task(
            session,
            source_type="COURIER",
            pickup_address_text="12 Oxford Street, Osu",
            pickup_latitude=Decimal(str(PICKUP_LAT)),
            pickup_longitude=Decimal(str(PICKUP_LNG)),
            now=NOW,
        )
        transition(
            session,
            task,
            DeliveryStatus.SEARCHING,
            actor_type=ActorType.SENDER,
            now=NOW,
        )
        session.commit()

        # Generated geography columns populated by PostgreSQL itself.
        rider_geography = session.scalar(
            text(
                "SELECT location_geography IS NOT NULL FROM rider_availability "
                "WHERE rider_id = :rider_id"
            ),
            {"rider_id": rider.id},
        )
        pickup_geography = session.scalar(
            text(
                "SELECT pickup_geography IS NOT NULL FROM delivery_tasks "
                "WHERE id = :task_id"
            ),
            {"task_id": task.id},
        )
        assert rider_geography is True
        assert pickup_geography is True

        offer = ensure_offer(session, task, config=DispatchConfig(), now=NOW)
        session.commit()
        assert offer is not None
        assert offer.rider_id == rider.id
        assert offer.ring_m == 2000
        assert offer.distance_m is not None and 800 < offer.distance_m < 1200

        # A rider beyond the outer ring is filtered by ST_DWithin.
        session.execute(
            text(
                "UPDATE rider_availability SET last_latitude = :lat "
                "WHERE rider_id = :rider_id"
            ),
            {"lat": PICKUP_LAT + 0.09, "rider_id": rider.id},  # ~10 km north
        )
        session.commit()
        far_task = create_delivery_task(
            session,
            source_type="COURIER",
            pickup_latitude=Decimal(str(PICKUP_LAT)),
            pickup_longitude=Decimal(str(PICKUP_LNG)),
            now=NOW,
        )
        transition(
            session,
            far_task,
            DeliveryStatus.SEARCHING,
            actor_type=ActorType.SENDER,
            now=NOW,
        )
        session.commit()
        # Expire the first offer so the rider is not holding a live one,
        # and use a fresh task the rider was never offered.
        session.execute(
            text("UPDATE dispatch_offers SET status = 'EXPIRED' WHERE id = :id"),
            {"id": offer.id},
        )
        session.commit()
        assert (
            ensure_offer(session, far_task, config=DispatchConfig(), now=NOW)
            is None
        )
        assert (
            session.scalar(
                select(DispatchOffer).where(DispatchOffer.task_id == far_task.id)
            )
            is None
        )
        assert isinstance(task, DeliveryTask)
    finally:
        session.rollback()
        session.close()
        engine.dispose()
