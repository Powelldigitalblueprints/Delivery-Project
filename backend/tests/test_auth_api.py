"""Focused tests for authentication endpoint routing and fail-closed SMS setup."""

import re
from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import auth as auth_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.core.redis import get_redis_client
from app.main import app
from app.modules.customers.models import CustomerProfile
from app.modules.identity.models import OtpVerification, User
from app.modules.identity.notifications import (
    NotificationOutbox,
    decrypt_notification,
)
from app.modules.identity.security import hash_password, verify_password


class RegistrationSessionStub:
    """Minimal database stub for the fail-closed registration test."""

    def scalar(self, statement):
        return None

    def add(self, instance):
        self.added_instance = instance

    def flush(self):
        pass

    def rollback(self):
        pass


def test_registration_fails_closed_without_sms_provider() -> None:
    def override_get_db():
        yield RegistrationSessionStub()

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).post(
            "/api/v1/auth/register",
            json={"phone": "0241234567", "password": "Correct-Horse-Battery-9"},
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json()["detail"] == "SMS verification is temporarily unavailable"


def test_authentication_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/resend-verification" in paths
    assert "/api/v1/auth/verify-phone" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/refresh" in paths
    assert "/api/v1/auth/logout" in paths
    assert "/api/v1/auth/password-reset/request" in paths
    assert "/api/v1/auth/password-reset/confirm" in paths
    assert "/api/v1/auth/me" in paths


# --- PENDING account OTP-resend dead-end ------------------------------------

_OTP_PEPPER = "test-otp-pepper-that-is-at-least-32-bytes"
_ENCRYPTION_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
_PHONE = "0241234567"
_PHONE_E164 = "+233241234567"


class _FakeRedis:
    def eval(self, *args) -> int:
        return 1  # rate limit always allows; limits are unit-tested


@pytest.fixture()
def auth_client(monkeypatch) -> Generator[tuple[TestClient, Session], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[
        User.__table__, OtpVerification.__table__,
        NotificationOutbox.__table__, CustomerProfile.__table__,
    ])
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    settings = Settings(
        otp_pepper=_OTP_PEPPER,
        notification_encryption_key=_ENCRYPTION_KEY,
        otp_cooldown_seconds=0,
    )
    monkeypatch.setattr(auth_endpoint, "get_settings", lambda: settings)

    def override_db() -> Generator[Session, None, None]:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis_client] = lambda: _FakeRedis()
    yield TestClient(app), session
    app.dependency_overrides.clear()
    session.close()
    engine.dispose()


def _seed_user(db: Session, *, status: str) -> User:
    user = User(
        id=uuid4(), phone_e164=_PHONE_E164, status=status,
        password_hash=hash_password("Original-Password-9"),
    )
    db.add(user)
    db.commit()
    return user


def _issued_code(db: Session) -> str:
    notification = db.scalars(
        select(NotificationOutbox)
        .order_by(NotificationOutbox.created_at.desc())
    ).first()
    assert notification is not None
    message = decrypt_notification(
        notification.encrypted_payload, _ENCRYPTION_KEY)
    match = re.search(r"\b(\d{6})\b", message)
    assert match is not None
    return match.group(1)


def test_resend_verification_unblocks_pending_account(auth_client) -> None:
    client, db = auth_client
    user = _seed_user(db, status="PENDING")

    response = client.post(
        "/api/v1/auth/resend-verification", json={"phone": _PHONE})
    assert response.status_code == 202, response.text
    assert db.scalar(select(OtpVerification)) is not None

    # The re-issued code actually verifies and activates the account.
    response = client.post(
        "/api/v1/auth/verify-phone",
        json={"phone": _PHONE, "code": _issued_code(db)})
    assert response.status_code == 200, response.text
    db.refresh(user)
    assert user.status == "ACTIVE"
    assert user.phone_verified_at is not None


def test_resend_verification_generic_for_active_and_unknown(auth_client) -> None:
    client, db = auth_client
    _seed_user(db, status="ACTIVE")

    for phone in (_PHONE, "0207654321"):  # active, then unknown
        response = client.post(
            "/api/v1/auth/resend-verification", json={"phone": phone})
        assert response.status_code == 202, response.text
    # No OTP issued for either, and the message does not enumerate.
    assert db.scalar(select(OtpVerification)) is None
    assert db.scalar(select(NotificationOutbox)) is None


def test_reregister_pending_phone_reissues_otp_keeps_password(auth_client) -> None:
    # The shipped UI's "request a new one" path re-submits register;
    # for a PENDING phone that must send a fresh code, without letting
    # the submitter replace the account password.
    client, db = auth_client
    user = _seed_user(db, status="PENDING")

    response = client.post("/api/v1/auth/register", json={
        "phone": _PHONE, "password": "Attacker-Password-9",
        "full_name": "Someone Else",
    })
    assert response.status_code == 202, response.text
    assert db.scalar(select(OtpVerification)) is not None
    db.refresh(user)
    assert user.status == "PENDING"
    assert verify_password("Original-Password-9", user.password_hash)
    assert not verify_password("Attacker-Password-9", user.password_hash)

    response = client.post(
        "/api/v1/auth/verify-phone",
        json={"phone": _PHONE, "code": _issued_code(db)})
    assert response.status_code == 200, response.text
    db.refresh(user)
    assert user.status == "ACTIVE"
