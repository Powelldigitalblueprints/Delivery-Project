"""Delivery task aggregate and its append-only event log (design §2, §7).

Courier and (later) marketplace orders are distinct records that each create
exactly one delivery task; dispatch, tracking, PIN, COD collection and rider
payout operate on the task. ``source_id`` therefore has no foreign key yet:
the courier order table arrives in slice 3 and the marketplace order later.

Coordinates are plain snapshot columns; slice 4 adds a PostGIS
``pickup_geography`` generated column (migration 0010) for dispatch
candidate search, mapped as server-generated with a string variant on
SQLite so unit tests stay portable.
"""

from datetime import datetime
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import (
    JSON,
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
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.modules.deliveries.state_machine import ACTIVE_ASSIGNMENT_STATUSES, DeliveryStatus

_STATUS_LIST = ", ".join(f"'{status.value}'" for status in DeliveryStatus)
_ACTIVE_LIST = ", ".join(f"'{status.value}'" for status in sorted(ACTIVE_ASSIGNMENT_STATUSES))
_ACTIVE_WHERE = f"assigned_rider_id IS NOT NULL AND status IN ({_ACTIVE_LIST})"
_IDEMPOTENCY_WHERE = "idempotency_key IS NOT NULL"

# JSONB on PostgreSQL, plain JSON elsewhere (SQLite unit tests).
JSONVariant = JSON().with_variant(postgresql.JSONB(), "postgresql")


class DeliveryTask(Base):
    __tablename__ = "delivery_tasks"
    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUS_LIST})", name="ck_delivery_tasks_status"),
        CheckConstraint(
            "source_type IN ('COURIER', 'MARKETPLACE')",
            name="ck_delivery_tasks_source_type",
        ),
        CheckConstraint(
            "proof_type IS NULL OR proof_type IN ('PIN', 'WITHOUT_PIN', 'RETURN_CODE')",
            name="ck_delivery_tasks_proof_type",
        ),
        CheckConstraint("version >= 0", name="ck_delivery_tasks_version"),
        CheckConstraint(
            "(pickup_latitude IS NULL AND pickup_longitude IS NULL) OR "
            "(pickup_latitude BETWEEN -90 AND 90 AND "
            "pickup_longitude BETWEEN -180 AND 180)",
            name="ck_delivery_tasks_pickup_coordinate_pair_range",
        ),
        CheckConstraint(
            "(dropoff_latitude IS NULL AND dropoff_longitude IS NULL) OR "
            "(dropoff_latitude BETWEEN -90 AND 90 AND "
            "dropoff_longitude BETWEEN -180 AND 180)",
            name="ck_delivery_tasks_dropoff_coordinate_pair_range",
        ),
        # One active delivery per rider (README invariant).
        Index(
            "uq_delivery_tasks_one_active_per_rider",
            "assigned_rider_id",
            unique=True,
            postgresql_where=text(_ACTIVE_WHERE),
            sqlite_where=text(_ACTIVE_WHERE),
        ),
        Index("ix_delivery_tasks_status_created", "status", "created_at"),
        Index("ix_delivery_tasks_source", "source_type", "source_id"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=DeliveryStatus.DRAFT_QUOTE.value
    )
    # Optimistic-concurrency version for guarded compare-and-swap transitions.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    assigned_rider_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="SET NULL")
    )

    # Immutable pickup/dropoff snapshots, populated at confirm (slice 3).
    pickup_address_text: Mapped[str | None] = mapped_column(String(480))
    pickup_latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    pickup_longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    # Generated from the pickup snapshot on PostgreSQL (migration 0010);
    # never written by the ORM.
    pickup_geography = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False).with_variant(
            String(255), "sqlite"
        ),
        server_default=FetchedValue(),
    )
    dropoff_address_text: Mapped[str | None] = mapped_column(String(480))
    dropoff_latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    dropoff_longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))

    # Proof of delivery/return; WITHOUT_PIN is an explicit, flagged exception
    # and is never recorded silently (design §2).
    proof_type: Mapped[str | None] = mapped_column(String(20))
    proof_photo_key: Mapped[str | None] = mapped_column(String(512))

    searching_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Slice 5 stage stamps; arriving_dropoff_at starts the wait timer.
    arriving_pickup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    arriving_dropoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unable_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returning_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class DeliveryEvent(Base):
    """Append-only audit/timeline row; one per transition (design §2)."""

    __tablename__ = "delivery_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('SENDER', 'RIDER', 'MERCHANT', 'ADMIN', 'SYSTEM')",
            name="ck_delivery_events_actor_type",
        ),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN ({_STATUS_LIST})",
            name="ck_delivery_events_from_status",
        ),
        CheckConstraint(
            f"to_status IN ({_STATUS_LIST})",
            name="ck_delivery_events_to_status",
        ),
        Index(
            "uq_delivery_events_task_idempotency_key",
            "task_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text(_IDEMPOTENCY_WHERE),
            sqlite_where=text(_IDEMPOTENCY_WHERE),
        ),
        Index("uq_delivery_events_task_seq", "task_id", "seq", unique=True),
        Index("ix_delivery_events_task_created", "task_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # Per-task sequence (the task version after the transition; 0 at
    # creation) so the tracking timeline orders correctly even when several
    # transitions share a timestamp.
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="CASCADE"), nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    event_metadata: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
