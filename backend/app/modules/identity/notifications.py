"""Encrypted transactional notification outbox and SMS worker."""

from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Index, String, Text, func
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.types import DateTime, Integer, Uuid

from app.core.database import Base


class SmsSender(Protocol):
    def send_sms(self, destination: str, message: str) -> None:
        """Send an SMS or raise when the provider rejects it."""


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        Index("ix_notification_outbox_ready", "status", "available_at", "created_at"),
        Index("ix_notification_outbox_locked", "status", "locked_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    channel: Mapped[str] = mapped_column(String(12), nullable=False, server_default="SMS")
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    encrypted_payload: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


def encrypt_notification(message: str, key: str) -> str:
    """Encrypt message content before it enters durable storage."""
    try:
        return Fernet(key.encode("ascii")).encrypt(message.encode("utf-8")).decode("ascii")
    except (ValueError, TypeError) as exc:
        raise ValueError("NOTIFICATION_ENCRYPTION_KEY must be a valid Fernet key") from exc


def decrypt_notification(payload: str, key: str) -> str:
    """Decrypt an outbox payload for the delivery worker."""
    try:
        return Fernet(key.encode("ascii")).decrypt(payload.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise ValueError("Notification payload cannot be decrypted") from exc


def enqueue_sms(db: Session, *, recipient: str, message: str, encryption_key: str, now: datetime | None = None) -> UUID:
    from uuid import uuid4

    notification_id = uuid4()
    db.add(
        NotificationOutbox(
            id=notification_id,
            recipient=recipient,
            encrypted_payload=encrypt_notification(message, encryption_key),
            status="PENDING",
            available_at=now or datetime.now(UTC),
        )
    )
    db.flush()
    return notification_id


def deliver_one_notification(
    db: Session,
    *,
    sender: SmsSender,
    encryption_key: str,
    now: datetime | None = None,
    stale_after_seconds: int = 300,
) -> bool:
    """Claim and deliver one message, using a short DB claim transaction."""
    current = now or datetime.now(UTC)
    stale_before = current - timedelta(seconds=stale_after_seconds)
    item = (
        db.query(NotificationOutbox)
        .filter(
            ((NotificationOutbox.status == "PENDING") & (NotificationOutbox.available_at <= current))
            | ((NotificationOutbox.status == "PROCESSING") & (NotificationOutbox.locked_at < stale_before))
        )
        .order_by(NotificationOutbox.created_at)
        .with_for_update(skip_locked=True)
        .first()
    )
    if item is None:
        return False

    item.status = "PROCESSING"
    item.locked_at = current
    db.commit()

    try:
        message = decrypt_notification(item.encrypted_payload, encryption_key)
        sender.send_sms(item.recipient, message)
    except Exception as exc:
        db.refresh(item)
        item.attempts += 1
        item.last_error = type(exc).__name__[:500]
        item.locked_at = None
        if item.attempts >= item.max_attempts:
            item.status = "FAILED"
            item.encrypted_payload = ""
        else:
            item.status = "PENDING"
            item.available_at = current + timedelta(seconds=min(3600, 30 * (2 ** (item.attempts - 1))))
        db.commit()
        return True

    db.refresh(item)
    item.status = "SENT"
    item.sent_at = datetime.now(UTC)
    item.locked_at = None
    item.encrypted_payload = ""
    item.last_error = None
    db.commit()
    return True
