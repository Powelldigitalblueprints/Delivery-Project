"""Contact-reveal audit, canned-message log, delivery ratings.

Contact reveals (design §4, decision D7).

Phone numbers are revealed only to the assigned rider (never on the
pre-accept offer card) and every reveal is logged here. Masked calling
through a vendor relay is deferred until volume justifies it (D7).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base


class ContactReveal(Base):
    __tablename__ = "contact_reveals"
    __table_args__ = (
        CheckConstraint(
            "viewer_role IN ('RIDER', 'SENDER')",
            name="ck_contact_reveals_viewer_role",
        ),
        Index("ix_contact_reveals_task_created", "task_id", "created_at"),
        Index("ix_contact_reveals_viewer_created", "viewer_user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="CASCADE"), nullable=False
    )
    order_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("courier_orders.id", ondelete="SET NULL")
    )
    viewer_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewer_role: Mapped[str] = mapped_column(String(20), nullable=False)
    # Comma-separated field names revealed, e.g. "sender_phone,recipient_phone".
    revealed_fields: Mapped[str] = mapped_column(String(240), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CannedMessageLog(Base):
    """One canned template sent via the SMS outbox (design §4, slice 8).

    In-app chat is out of scope v1; canned messages are the whole
    sender/rider messaging surface. The log is the audit trail and the
    anti-spam cooldown basis. Message text is a fixed template, so only
    the template key is stored.
    """

    __tablename__ = "canned_message_logs"
    __table_args__ = (
        CheckConstraint(
            "sender_role IN ('RIDER', 'SENDER')",
            name="ck_canned_message_logs_sender_role",
        ),
        CheckConstraint(
            "recipient_role IN ('RECIPIENT', 'SENDER')",
            name="ck_canned_message_logs_recipient_role",
        ),
        Index("ix_canned_message_logs_task_created", "task_id", "created_at"),
        Index(
            "ix_canned_message_logs_task_template_created",
            "task_id",
            "template_key",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="CASCADE"),
        nullable=False,
    )
    order_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("courier_orders.id", ondelete="SET NULL")
    )
    sender_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    sender_role: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient_role: Mapped[str] = mapped_column(String(20), nullable=False)
    template_key: Mapped[str] = mapped_column(String(60), nullable=False)
    notification_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DeliveryRating(Base):
    """Sender's one rating of a completed delivery (design §6/§8).

    One per task; the rider is snapshotted so later reassignment
    history cannot move the rating. Aggregate rider rating display is
    a later slice (tracking already labels rating "when it exists").
    """

    __tablename__ = "delivery_ratings"
    __table_args__ = (
        CheckConstraint(
            "stars BETWEEN 1 AND 5", name="ck_delivery_ratings_stars"
        ),
        Index("uq_delivery_ratings_one_per_task", "task_id", unique=True),
        Index("ix_delivery_ratings_rider_created", "rider_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rider_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="SET NULL")
    )
    sender_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    stars: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
