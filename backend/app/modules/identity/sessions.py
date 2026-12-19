"""Database-backed session creation, refresh rotation, and revocation."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.identity.models import UserSession
from app.modules.identity.tokens import InvalidTokenError, TokenPair, TokenService


def _as_utc(value: datetime) -> datetime:
    """Treat naive datetimes returned by SQLite as UTC for test portability."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def create_session(
    db: Session,
    *,
    user_id: UUID,
    token_service: TokenService,
    device_id: str | None = None,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> TokenPair:
    session_id = uuid4()
    pair = token_service.issue_pair(user_id, session_id)
    db.add(
        UserSession(
            id=session_id,
            user_id=user_id,
            refresh_token_hash=token_service.hash_refresh_token(pair.refresh_token),
            device_id=device_id,
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=pair.refresh_expires_at,
        )
    )
    db.flush()
    return pair


def rotate_refresh_session(
    db: Session,
    *,
    refresh_token: str,
    token_service: TokenService,
) -> tuple[UUID, TokenPair]:
    token_hash = token_service.hash_refresh_token(refresh_token)
    session = db.scalar(
        select(UserSession)
        .where(UserSession.refresh_token_hash == token_hash)
        .with_for_update()
    )
    now = datetime.now(UTC)
    if (
        session is None
        or session.revoked_at is not None
        or _as_utc(session.expires_at) <= now
    ):
        raise InvalidTokenError("Invalid or expired refresh token")

    pair = token_service.issue_pair(session.user_id, session.id)
    session.refresh_token_hash = token_service.hash_refresh_token(pair.refresh_token)
    session.expires_at = pair.refresh_expires_at
    session.last_seen_at = now
    db.flush()
    return session.user_id, pair


def revoke_session(db: Session, *, session_id: UUID, user_id: UUID) -> bool:
    session = db.scalar(
        select(UserSession)
        .where(UserSession.id == session_id, UserSession.user_id == user_id)
        .with_for_update()
    )
    if session is None or session.revoked_at is not None:
        return False
    session.revoked_at = datetime.now(UTC)
    db.flush()
    return True
