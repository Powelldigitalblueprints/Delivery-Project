"""Transactional OTP challenge creation and verification."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.identity.models import OtpVerification
from app.modules.identity.notifications import enqueue_sms
from app.modules.identity.security import generate_otp, hash_otp, verify_otp

_RATE_LIMIT_SCRIPT = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local cooldown_ms = tonumber(ARGV[2])
local hourly_limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - 3600000)
local latest = redis.call('ZREVRANGE', key, 0, 0, 'WITHSCORES')
if #latest > 0 and now_ms - tonumber(latest[2]) < cooldown_ms then
    return 0
end
if redis.call('ZCARD', key) >= hourly_limit then
    return -1
end
redis.call('ZADD', key, now_ms, member)
redis.call('EXPIRE', key, 3700)
return 1
"""


class OtpRateLimitError(Exception):
    """Raised when an OTP destination exceeds issuance limits."""


class OtpRateLimitUnavailable(Exception):
    """Raised when the distributed rate-limit service is unavailable."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _reserve_rate_limit(
    redis_client: Any,
    *,
    destination: str,
    purpose: str,
    now: datetime,
    cooldown_seconds: int,
    hourly_limit: int,
) -> None:
    identity = sha256(f"{destination}|{purpose}".encode("utf-8")).hexdigest()
    key = f"otp:issuance:{identity}"
    try:
        result = redis_client.eval(
            _RATE_LIMIT_SCRIPT,
            1,
            key,
            int(now.timestamp() * 1000),
            cooldown_seconds * 1000,
            hourly_limit,
            str(uuid4()),
        )
    except RedisError as exc:
        raise OtpRateLimitUnavailable("OTP rate limiting is unavailable") from exc
    if int(result) == 0:
        raise OtpRateLimitError("Please wait before requesting another code")
    if int(result) == -1:
        raise OtpRateLimitError("OTP request limit reached")
    if int(result) != 1:
        raise OtpRateLimitUnavailable("OTP rate limiting returned an invalid result")


def issue_sms_otp(
    db: Session,
    *,
    destination: str,
    purpose: str,
    pepper: str,
    redis_client: Any,
    encryption_key: str,
    ttl_seconds: int = 300,
    cooldown_seconds: int = 60,
    hourly_limit: int = 5,
    now: datetime | None = None,
    code_factory: Callable[[], str] = generate_otp,
) -> UUID:
    """Persist a hashed challenge and encrypted SMS in one DB transaction."""
    if not destination or not purpose:
        raise ValueError("OTP destination and purpose are required")
    if ttl_seconds <= 0 or cooldown_seconds < 0 or hourly_limit < 1:
        raise ValueError("OTP timing and rate-limit settings are invalid")

    issued_at = _utc(now or datetime.now(UTC))
    _reserve_rate_limit(
        redis_client,
        destination=destination,
        purpose=purpose,
        now=issued_at,
        cooldown_seconds=cooldown_seconds,
        hourly_limit=hourly_limit,
    )

    recent = db.scalars(
        select(OtpVerification)
        .where(
            OtpVerification.destination == destination,
            OtpVerification.purpose == purpose,
            OtpVerification.channel == "SMS",
            OtpVerification.consumed_at.is_(None),
        )
        .order_by(OtpVerification.created_at.desc())
        .with_for_update()
    ).all()

    code = code_factory()
    challenge_id = uuid4()
    db.add(
        OtpVerification(
            id=challenge_id,
            destination=destination,
            channel="SMS",
            purpose=purpose,
            code_hash=hash_otp(
                code,
                destination=destination,
                purpose=purpose,
                pepper=pepper,
            ),
            expires_at=issued_at + timedelta(seconds=ttl_seconds),
            created_at=issued_at,
        )
    )
    for previous in recent:
        previous.consumed_at = issued_at

    enqueue_sms(
        db,
        recipient=destination,
        message=f"Your verification code is {code}. It expires in {max(1, ttl_seconds // 60)} minutes.",
        encryption_key=encryption_key,
        now=issued_at,
    )
    db.flush()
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
