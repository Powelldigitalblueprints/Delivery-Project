"""Push subscription + outbox models (migration 0016).

A subscription is one browser/device for one signed-in user; the
endpoint is unique, so re-subscribing (or a different user signing in
on the same browser) reassigns that device instead of duplicating it.
The outbox mirrors the SMS notification outbox: event rows are written
in the SAME transaction as the state change (offer/assigned/delivered)
and a worker sends them, so a rolled-back transition never pushes and
a committed one is never lost. Payloads carry no phone numbers,
addresses or codes — title/body/reference/url only.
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
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base

PUSH_EVENT_TYPES = ("RIDER_OFFER", "RIDER_ASSIGNED", "DELIVERED")
DEVICE_PLATFORMS = ("android", "ios")
PUSH_OUTBOX_STATUSES = ("PENDING", "PROCESSING", "SENT", "FAILED", "EXPIRED")
_EVENT_LIST = ", ".join(f"'{event}'" for event in PUSH_EVENT_TYPES)
_STATUS_LIST = ", ".join(f"'{status}'" for status in PUSH_OUTBOX_STATUSES)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (
        Index("uq_push_subscriptions_endpoint_hash", "endpoint_hash", unique=True),
        Index("ix_push_subscriptions_user", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Full push-service URL (capability URL: treat as a secret, never log).
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    # sha256(endpoint) hex: unique lookup without indexing long text.
    endpoint_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    p256dh: Mapped[str] = mapped_column(String(255), nullable=False)
    auth: Mapped[str] = mapped_column(String(255), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeviceToken(Base):
    """One native-app device (FCM registration token) for one user.

    Mirrors PushSubscription: the token is the device identity
    (unique by sha256 hash), so a different user signing in on the
    same phone reassigns the device instead of duplicating it.
    Tokens are capability secrets: never log them.
    """

    __tablename__ = "device_tokens"
    __table_args__ = (
        CheckConstraint(
            "platform IN ('android', 'ios')", name="ck_device_tokens_platform"
        ),
        Index("uq_device_tokens_token_hash", "token_hash", unique=True),
        Index("ix_device_tokens_user", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    token: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PushOutbox(Base):
    __tablename__ = "push_outbox"
    __table_args__ = (
        CheckConstraint(f"event_type IN ({_EVENT_LIST})", name="ck_push_outbox_event_type"),
        CheckConstraint(f"status IN ({_STATUS_LIST})", name="ck_push_outbox_status"),
        CheckConstraint(
            "urgency IN ('very-low', 'low', 'normal', 'high')",
            name="ck_push_outbox_urgency",
        ),
        CheckConstraint(
            "attempts >= 0 AND max_attempts BETWEEN 1 AND 10",
            name="ck_push_outbox_attempts",
        ),
        CheckConstraint("ttl_seconds >= 0", name="ck_push_outbox_ttl"),
        Index("uq_push_outbox_dedupe_key", "dedupe_key", unique=True),
        Index("ix_push_outbox_ready", "status", "available_at", "created_at"),
        Index("ix_push_outbox_locked", "status", "locked_at"),
        Index("ix_push_outbox_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # SET NULL on subscription prune (404/410) so the audit row survives.
    subscription_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("push_subscriptions.id", ondelete="SET NULL"),
    )
    # Native (FCM) rows set this instead of subscription_id; exactly
    # one of the two is set on rows enqueued after migration 0017.
    # SET NULL on token prune (UNREGISTERED) keeps the audit row.
    device_token_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("device_tokens.id", ondelete="SET NULL"),
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # "{event}:{entity_id}:{subscription_id}" — one push per device per event.
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    # JSON: {title, body, url, tag, event_type}. No PII, no codes.
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    urgency: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="normal"
    )
    ttl_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="3600"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="PENDING"
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="5"
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Hard deadline: an offer push after the offer expires is noise.
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )
