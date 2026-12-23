"""Rider availability/location and dispatch offer models (design §3, §7).

Latest rider position lives on ``rider_availability`` (one row per rider)
with throttled history in ``rider_locations`` for dispute evidence. On
PostgreSQL both the rider position and the task pickup carry a PostGIS
``geography(Point, 4326)`` generated column (migration 0010) with a GiST
index, and candidate search uses ``ST_DWithin``/``ST_Distance``. The ORM
maps those columns as server-generated (``FetchedValue``) with a string
variant on SQLite, where candidate search falls back to haversine in
Python so unit tests stay portable. Latitude/longitude columns are the
authoritative values everywhere; the geography columns derive from them.

``dispatch_offers`` is the dispatch audit log: every sequential offer,
decline and expiry is a row. Partial unique indexes enforce at most one
live (OFFERED) offer per task and per rider.
"""

from datetime import datetime
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    FetchedValue,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base

OFFER_STATUSES = ("OFFERED", "ACCEPTED", "DECLINED", "EXPIRED", "CANCELLED")
_OFFER_LIST = ", ".join(f"'{status}'" for status in OFFER_STATUSES)
_LIVE_OFFER_WHERE = "status = 'OFFERED'"


def geography_point_column() -> Geography:
    """PostGIS geography on PostgreSQL, plain string elsewhere (SQLite)."""
    return Geography(
        geometry_type="POINT", srid=4326, spatial_index=False
    ).with_variant(String(255), "sqlite")


class RiderAvailability(Base):
    __tablename__ = "rider_availability"
    __table_args__ = (
        CheckConstraint(
            "(last_latitude IS NULL AND last_longitude IS NULL) OR "
            "(last_latitude BETWEEN -90 AND 90 AND "
            "last_longitude BETWEEN -180 AND 180)",
            name="ck_rider_availability_coordinate_pair_range",
        ),
        Index(
            "ix_rider_availability_online_location",
            "is_online",
            "last_location_at",
        ),
    )

    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    is_online: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    online_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the rider last became free to take work; fairness tie-break.
    idle_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    last_longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    last_accuracy_m: Mapped[int | None] = mapped_column(Integer)
    last_location_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Generated from last_latitude/last_longitude on PostgreSQL (0010).
    location_geography = mapped_column(
        geography_point_column(), server_default=FetchedValue()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RiderLocation(Base):
    """Throttled location history (dispute evidence, design §3)."""

    __tablename__ = "rider_locations"
    __table_args__ = (
        CheckConstraint(
            "latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180",
            name="ck_rider_locations_coordinate_range",
        ),
        Index("ix_rider_locations_rider_recorded", "rider_id", "recorded_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="CASCADE"), nullable=False
    )
    latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    accuracy_m: Mapped[int | None] = mapped_column(Integer)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DispatchOffer(Base):
    """One sequential offer of a task to one rider (design §3)."""

    __tablename__ = "dispatch_offers"
    __table_args__ = (
        CheckConstraint(f"status IN ({_OFFER_LIST})", name="ck_dispatch_offers_status"),
        CheckConstraint("ring_m > 0", name="ck_dispatch_offers_ring_positive"),
        CheckConstraint(
            "distance_m IS NULL OR distance_m >= 0",
            name="ck_dispatch_offers_distance_nonnegative",
        ),
        # At most one live offer per task (sequential, not broadcast) and
        # at most one live offer held by a rider at a time.
        Index(
            "uq_dispatch_offers_one_live_per_task",
            "task_id",
            unique=True,
            postgresql_where=text(_LIVE_OFFER_WHERE),
            sqlite_where=text(_LIVE_OFFER_WHERE),
        ),
        Index(
            "uq_dispatch_offers_one_live_per_rider",
            "rider_id",
            unique=True,
            postgresql_where=text(_LIVE_OFFER_WHERE),
            sqlite_where=text(_LIVE_OFFER_WHERE),
        ),
        Index("ix_dispatch_offers_task_status", "task_id", "status"),
        Index("ix_dispatch_offers_rider_status", "rider_id", "status"),
        Index("ix_dispatch_offers_status_expires", "status", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="CASCADE"), nullable=False
    )
    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="OFFERED")
    # Search ring (metres) this offer was made from, and the rider's
    # straight-line distance to pickup at offer time.
    ring_m: Mapped[int] = mapped_column(Integer, nullable=False)
    distance_m: Mapped[int | None] = mapped_column(Integer)
    offered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decline_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
