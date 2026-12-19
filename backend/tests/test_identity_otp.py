# ruff: noqa: I001
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.modules.identity.models import OtpVerification
from app.modules.identity.otp import (
    OtpRateLimitError,
    issue_sms_otp,
    verify_sms_otp,
)


PEPPER = "test-otp-pepper-that-is-at-least-32-bytes"


class FakeSmsSender:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send_sms(self, destination: str, message: str) -> None:
        self.messages.append((destination, message))


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[OtpVerification.__table__])
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_issue_and_verify_otp(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        sender=sender,
        now=issued,
        code_factory=lambda: "123456",
    )
    record = db_session.query(OtpVerification).one()

    assert record.code_hash != "123456"
    assert "123456" in sender.messages[0][1]
    assert verify_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        code="123456",
        pepper=PEPPER,
        now=issued + timedelta(seconds=10),
    )
    assert record.consumed_at is not None
    assert not verify_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        code="123456",
        pepper=PEPPER,
        now=issued + timedelta(seconds=11),
    )


def test_wrong_code_increments_attempts(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233201234567",
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        sender=sender,
        now=issued,
        code_factory=lambda: "654321",
    )

    assert not verify_sms_otp(
        db_session,
        destination="+233201234567",
        purpose="PHONE_VERIFICATION",
        code="000000",
        pepper=PEPPER,
        now=issued + timedelta(seconds=5),
    )
    assert db_session.query(OtpVerification).one().attempt_count == 1


def test_expired_code_is_rejected_and_consumed(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233551234567",
        purpose="PASSWORD_RESET",
        pepper=PEPPER,
        sender=sender,
        now=issued,
        ttl_seconds=60,
        code_factory=lambda: "222222",
    )

    assert not verify_sms_otp(
        db_session,
        destination="+233551234567",
        purpose="PASSWORD_RESET",
        code="222222",
        pepper=PEPPER,
        now=issued + timedelta(seconds=61),
    )
    assert db_session.query(OtpVerification).one().consumed_at is not None


def test_issuance_cooldown_is_enforced(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        sender=sender,
        now=issued,
        code_factory=lambda: "123456",
    )

    with pytest.raises(OtpRateLimitError):
        issue_sms_otp(
            db_session,
            destination="+233241234567",
            purpose="PHONE_VERIFICATION",
            pepper=PEPPER,
            sender=sender,
            now=issued + timedelta(seconds=20),
            code_factory=lambda: "234567",
        )
    assert len(sender.messages) == 1


def test_new_otp_invalidates_previous_code(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        sender=sender,
        now=issued,
        code_factory=lambda: "123456",
    )
    issue_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        sender=sender,
        now=issued + timedelta(seconds=61),
        code_factory=lambda: "234567",
    )

    assert not verify_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        code="123456",
        pepper=PEPPER,
        now=issued + timedelta(seconds=62),
    )
    assert verify_sms_otp(
        db_session,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        code="234567",
        pepper=PEPPER,
        now=issued + timedelta(seconds=62),
    )


def test_hourly_limit_is_enforced(db_session: Session) -> None:
    sender = FakeSmsSender()
    issued = datetime.now(UTC)
    for offset in (0, 61, 122, 183, 244):
        issue_sms_otp(
            db_session,
            destination="+233241234567",
            purpose="PHONE_VERIFICATION",
            pepper=PEPPER,
            sender=sender,
            now=issued + timedelta(seconds=offset),
            cooldown_seconds=60,
            code_factory=lambda: "123456",
        )

    with pytest.raises(OtpRateLimitError):
        issue_sms_otp(
            db_session,
            destination="+233241234567",
            purpose="PHONE_VERIFICATION",
            pepper=PEPPER,
            sender=sender,
            now=issued + timedelta(seconds=305),
            cooldown_seconds=60,
            code_factory=lambda: "123456",
        )
