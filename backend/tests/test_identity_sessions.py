from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.modules.identity.models import User, UserSession
from app.modules.identity.sessions import create_session, revoke_session, rotate_refresh_session
from app.modules.identity.tokens import InvalidTokenError, TokenService


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[User.__table__, UserSession.__table__])
    with Session(engine) as session:
        yield session
    engine.dispose()


def add_active_user(db: Session) -> User:
    user = User(
        id=uuid4(),
        phone_e164="+233241234567",
        status="ACTIVE",
    )
    db.add(user)
    db.flush()
    return user


def test_create_and_rotate_refresh_session(db_session: Session) -> None:
    user = add_active_user(db_session)
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")

    original = create_session(
        db_session,
        user_id=user.id,
        token_service=service,
        device_id="device-1",
    )
    user_id, rotated = rotate_refresh_session(
        db_session,
        refresh_token=original.refresh_token,
        token_service=service,
    )

    assert user_id == user.id
    assert rotated.refresh_token != original.refresh_token
    assert service.decode_access_token(rotated.access_token)["sub"] == str(user.id)
    with pytest.raises(InvalidTokenError):
        rotate_refresh_session(
            db_session,
            refresh_token=original.refresh_token,
            token_service=service,
        )


def test_revoked_session_cannot_be_refreshed(db_session: Session) -> None:
    user = add_active_user(db_session)
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")
    pair = create_session(db_session, user_id=user.id, token_service=service)
    session = db_session.query(UserSession).one()

    assert revoke_session(db_session, session_id=session.id, user_id=user.id)
    assert not revoke_session(db_session, session_id=session.id, user_id=user.id)
    with pytest.raises(InvalidTokenError):
        rotate_refresh_session(
            db_session,
            refresh_token=pair.refresh_token,
            token_service=service,
        )


def test_session_cannot_be_revoked_by_another_user(db_session: Session) -> None:
    user = add_active_user(db_session)
    other_user = User(
        id=uuid4(),
        phone_e164="+233201234567",
        status="ACTIVE",
    )
    db_session.add(other_user)
    db_session.flush()
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")
    create_session(db_session, user_id=user.id, token_service=service)
    session = db_session.query(UserSession).one()

    assert not revoke_session(db_session, session_id=session.id, user_id=other_user.id)
