"""Transactional SMS OTP issuance and verification services."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.identity.models import OtpVerification
from app.modules.identity.security import generate_otp, hash_otp, verify_otp


class SmsSender(Protocol):
    """Provider adapter contract. Implementations must raise on delivery failure."""

    def send_sms(self, destination: str, message: str) -> None:
        """Send a text message and raise if the provider rejects the request."""


class OtpRateLimitError(Exception):
    """Raised when an OTP destination exceeds issuance limits."""


class OtpDeliveryError(Exception):
    """Raised when the configured SMS provider cannot accept the message."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def issue_sms_otp(
    db: Session,
    *,
    destination: str,
    purpose: str,
    pepper: str,
    sender: SmsSender,
    ttl_seconds: int = 300,
    cooldown_seconds: int = 60,
    hourly_limit: int = 5,
    now: datetime | None = None,
    code_factory: Callable[[], str] = generate_otp,
) -> UUID:
    """Persist and deliver a one-time code. The caller owns transaction commit."""
    if not destination or not purpose:
        raise ValueError("OTP destination and purpose are required")
    if ttl_seconds <= 0 or cooldown_seconds < 0 or hourly_limit < 1:
        raise ValueError("OTP timing and rate-limit settings are invalid")

    issued_at = now or datetime.now(UTC)
    issued_at = _utc(issued_at)
    recent = db.scalars(
        select(OtpVerification)
        .where(
            OtpVerification.destination == destination,
            OtpVerification.purpose == purpose,
            OtpVerification.channel == "SMS",
            OtpVerification.created_at >= issued_at - timedelta(hours=1),
        )
        .order_by(OtpVerification.created_at.desc())
        .with_for_update()
    ).all()

    if recent and _utc(recent[0].created_at) > issued_at - timedelta(seconds=cooldown_seconds):
        raise OtpRateLimitError("Please wait before requesting another code")
    if len(recent) >= hourly_limit:
        raise OtpRateLimitError("OTP request limit reached")

    code = code_factory()
    code_hash = hash_otp(
        code,
        destination=destination,
        purpose=purpose,
        pepper=pepper,
    )
    challenge_id = uuid4()
    challenge = OtpVerification(
        id=challenge_id,
        destination=destination,
        channel="SMS",
        purpose=purpose,
        code_hash=code_hash,
        expires_at=issued_at + timedelta(seconds=ttl_seconds),
        created_at=issued_at,
    )
    db.add(challenge)

    # Invalidate older codes before delivery. A failed delivery must be rolled back
    # by the caller so the previous valid challenge remains usable.
    for previous in recent:
        if previous.consumed_at is None:
            previous.consumed_at = issued_at
    db.flush()

    try:
        sender.send_sms(destination, f"Your verification code is {code}. It expires in {ttl_seconds // 60 or 1} minutes.")
    except Exception as exc:
        raise OtpDeliveryError("SMS delivery failed") from exc

    return challenge_id


def verify_sms_otp(
    db: Session,
    *,
    destination: str,
    purpose: str,
    code: str,
    pepper: str,
    max_attempts: int = 10,
    now: datetime | None = None,
) -> bool:
    """Verify the latest unused SMS code and persist failed-attempt counts."""
    if max_attempts < 1 or max_attempts > 10:
        raise ValueError("max_attempts must be between 1 and 10")

    checked_at = _utc(now or datetime.now(UTC))
    challenge = db.scalar(
        select(OtpVerification)
        .where(
            OtpVerification.destination == destination,
            OtpVerification.purpose == purpose,
            OtpVerification.channel == "SMS",
            OtpVerification.consumed_at.is_(None),
        )
        .order_by(OtpVerification.created_at.desc(), OtpVerification.id.desc())
        .limit(1)
        .with_for_update()
    )
    if challenge is None or challenge.attempt_count >= max_attempts:
        return False
    if _utc(challenge.expires_at) <= checked_at:
        challenge.consumed_at = checked_at
        db.flush()
        return False

    challenge.attempt_count += 1
    valid = verify_otp(
        code,
        challenge.code_hash,
        destination=destination,
        purpose=purpose,
        pepper=pepper,
    )
    if valid or challenge.attempt_count >= max_attempts:
        challenge.consumed_at = checked_at
    db.flush()
    return valid
