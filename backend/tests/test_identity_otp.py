"""OTP challenge and Redis issuance rate-limit tests."""

# ruff: noqa: I001
from datetime import UTC, datetime, timedelta

import pytest
from redis.exceptions import RedisError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.modules.identity.models import OtpVerification
from app.modules.identity.notifications import NotificationOutbox, decrypt_notification
from app.modules.identity.otp import (
    OtpRateLimitError,
    OtpRateLimitUnavailable,
    issue_sms_otp,
    verify_sms_otp,
)

PEPPER = "test-otp-pepper-that-is-at-least-32-bytes"
ENCRYPTION_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="


class FakeRedis:
    def __init__(self) -> None:
        self.entries: dict[str, list[tuple[int, str]]] = {}
        self.fail = False

    def eval(self, script: str, numkeys: int, key: str, now_ms: int, cooldown_ms: int, limit: int, member: str) -> int:
        if self.fail:
            raise RedisError("redis unavailable")
        recent = [(score, value) for score, value in self.entries.get(key, []) if score > now_ms - 3_600_000]
        if recent and now_ms - max(score for score, _ in recent) < cooldown_ms:
            self.entries[key] = recent
            return 0
        if len(recent) >= limit:
            self.entries[key] = recent
            return -1
        recent.append((now_ms, member))
        self.entries[key] = recent
        return 1


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[OtpVerification.__table__, NotificationOutbox.__table__])
    with Session(engine) as session:
        yield session
    engine.dispose()


def issue(db: Session, redis_client: FakeRedis, *, phone: str = "+233241234567", now: datetime, code: str = "123456", cooldown: int = 60, hourly_limit: int = 5) -> None:
    issue_sms_otp(
        db,
        destination=phone,
        purpose="PHONE_VERIFICATION",
        pepper=PEPPER,
        redis_client=redis_client,
        encryption_key=ENCRYPTION_KEY,
        now=now,
        cooldown_seconds=cooldown,
        hourly_limit=hourly_limit,
        code_factory=lambda: code,
    )


def test_issue_and_verify_otp_stores_hash_and_encrypted_message(db_session: Session) -> None:
    redis_client = FakeRedis()
    issued = datetime.now(UTC)
    issue(db_session, redis_client, now=issued)
    record = db_session.query(OtpVerification).one()
    notification = db_session.query(NotificationOutbox).one()

    assert record.code_hash != "123456"
    assert "123456" not in notification.encrypted_payload
    assert decrypt_notification(notification.encrypted_payload, ENCRYPTION_KEY).endswith("123456. It expires in 5 minutes.")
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
    issued = datetime.now(UTC)
    issue(db_session, FakeRedis(), phone="+233201234567", now=issued, code="654321")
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
    issued = datetime.now(UTC)
    issue_sms_otp(
        db_session,
        destination="+233551234567",
        purpose="PASSWORD_RESET",
        pepper=PEPPER,
        redis_client=FakeRedis(),
        encryption_key=ENCRYPTION_KEY,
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


def test_redis_atomic_cooldown_is_enforced(db_session: Session) -> None:
    redis_client = FakeRedis()
    issued = datetime.now(UTC)
    issue(db_session, redis_client, now=issued)
    with pytest.raises(OtpRateLimitError):
        issue(db_session, redis_client, now=issued + timedelta(seconds=20), code="234567")
    assert db_session.query(OtpVerification).count() == 1


def test_new_otp_invalidates_previous_code(db_session: Session) -> None:
    redis_client = FakeRedis()
    issued = datetime.now(UTC)
    issue(db_session, redis_client, now=issued)
    issue(db_session, redis_client, now=issued + timedelta(seconds=61), code="234567")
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


def test_redis_hourly_limit_is_enforced(db_session: Session) -> None:
    redis_client = FakeRedis()
    issued = datetime.now(UTC)
    for offset in (0, 61, 122, 183, 244):
        issue(db_session, redis_client, now=issued + timedelta(seconds=offset))
    with pytest.raises(OtpRateLimitError):
        issue(db_session, redis_client, now=issued + timedelta(seconds=305))


def test_redis_failure_fails_closed(db_session: Session) -> None:
    redis_client = FakeRedis()
    redis_client.fail = True
    with pytest.raises(OtpRateLimitUnavailable):
        issue(db_session, redis_client, now=datetime.now(UTC))
    assert db_session.query(OtpVerification).count() == 0
