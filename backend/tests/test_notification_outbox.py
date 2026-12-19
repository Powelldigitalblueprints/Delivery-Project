"""Tests for encrypted notification outbox delivery and retry handling."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.modules.identity.notifications import (
    NotificationOutbox,
    deliver_one_notification,
    enqueue_sms,
)

ENCRYPTION_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="


class RecordingSender:
    def __init__(self, should_fail: bool = False) -> None:
        self.messages: list[tuple[str, str]] = []
        self.should_fail = should_fail

    def send_sms(self, destination: str, message: str) -> None:
        if self.should_fail:
            raise RuntimeError("provider unavailable")
        self.messages.append((destination, message))


def make_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[NotificationOutbox.__table__])
    return engine, Session(engine)


def test_outbox_delivery_marks_sent_and_redacts_payload() -> None:
    engine, db = make_session()
    try:
        enqueue_sms(
            db,
            recipient="+233241234567",
            message="Your code is 123456",
            encryption_key=ENCRYPTION_KEY,
        )
        db.commit()
        sender = RecordingSender()

        assert deliver_one_notification(db, sender=sender, encryption_key=ENCRYPTION_KEY)
        item = db.query(NotificationOutbox).one()
        assert sender.messages == [("+233241234567", "Your code is 123456")]
        assert item.status == "SENT"
        assert item.encrypted_payload == ""
        assert item.sent_at is not None
    finally:
        db.close()
        engine.dispose()


def test_outbox_failure_schedules_retry_without_exposing_payload() -> None:
    engine, db = make_session()
    try:
        created = datetime.now(UTC)
        enqueue_sms(
            db,
            recipient="+233241234567",
            message="Your code is 123456",
            encryption_key=ENCRYPTION_KEY,
            now=created,
        )
        db.commit()

        assert deliver_one_notification(
            db,
            sender=RecordingSender(should_fail=True),
            encryption_key=ENCRYPTION_KEY,
            now=created,
        )
        item = db.query(NotificationOutbox).one()
        assert item.status == "PENDING"
        assert item.attempts == 1
        assert item.last_error == "RuntimeError"
        assert item.available_at.replace(tzinfo=UTC) >= created + timedelta(seconds=29)
        assert item.encrypted_payload
    finally:
        db.close()
        engine.dispose()


def test_outbox_does_not_claim_message_before_available_at() -> None:
    engine, db = make_session()
    try:
        future = datetime.now(UTC) + timedelta(minutes=5)
        enqueue_sms(
            db,
            recipient="+233241234567",
            message="Future message",
            encryption_key=ENCRYPTION_KEY,
            now=future,
        )
        db.commit()
        assert not deliver_one_notification(
            db,
            sender=RecordingSender(),
            encryption_key=ENCRYPTION_KEY,
            now=datetime.now(UTC),
        )
    finally:
        db.close()
        engine.dispose()
