"""Append-only audit records for administrator decisions and ops.

Slice 1 added ``admin_review_events`` (rider/merchant review). Slice 8
adds the generic ``admin_audit_events`` log every admin-ops and claims
endpoint writes (mutations and sensitive reads alike) and
``without_pin_reviews``, the recorded disposition for each flagged
deliver-without-PIN exception (design §2: never silent, always reviewed).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.modules.deliveries.models import JSONVariant

WITHOUT_PIN_DISPOSITIONS = ("ACCEPTED", "ESCALATED", "INVALID_PROOF")


class AdminReviewEvent(Base):
    __tablename__ = "admin_review_events"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('RIDER', 'MERCHANT')",
            name="ck_admin_review_events_entity_type",
        ),
        CheckConstraint(
            "action IN ('APPROVE', 'REJECT', 'SUSPEND')",
            name="ck_admin_review_events_action",
        ),
        Index(
            "ix_admin_review_events_entity_created",
            "entity_type",
            "entity_id",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    from_status: Mapped[str] = mapped_column(String(20), nullable=False)
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AdminAuditEvent(Base):
    """One row per admin-ops/claims action, including sensitive reads.

    ``entity_id`` is nullable for list/queue views; ``metadata`` carries
    the filters or before/after facts, never phone numbers or secrets.
    """

    __tablename__ = "admin_audit_events"
    __table_args__ = (
        Index("ix_admin_audit_events_actor_created", "actor_user_id", "created_at"),
        Index(
            "ix_admin_audit_events_entity_created",
            "entity_type",
            "entity_id",
            "created_at",
        ),
        Index("ix_admin_audit_events_action_created", "action", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entity_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    event_metadata: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WithoutPinReview(Base):
    """Recorded disposition for one WITHOUT_PIN delivery (design §2).

    Exactly one disposition per task in v1; the queue is every flagged
    task with no row here. An INVALID_PROOF/ESCALATED disposition does
    not itself move money — it routes the case to claims/fraud handling.
    """

    __tablename__ = "without_pin_reviews"
    __table_args__ = (
        CheckConstraint(
            "disposition IN ('ACCEPTED', 'ESCALATED', 'INVALID_PROOF')",
            name="ck_without_pin_reviews_disposition",
        ),
        Index("uq_without_pin_reviews_one_per_task", "task_id", unique=True),
        Index("ix_without_pin_reviews_created", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    order_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("courier_orders.id", ondelete="SET NULL")
    )
    disposition: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
