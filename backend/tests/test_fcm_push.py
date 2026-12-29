"""Native push (FCM): fail-closed config, device tokens, outbox, sender.

The service account in these tests is synthetic with an ephemeral
RSA key generated per run; no credential material is committed and
the HTTP transport is faked — nothing touches Firebase.
"""

import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import push as push_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.dispatch.service import DispatchConfig
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.jobs.service import JobConfig
from app.modules.push.fcm import (
    DeviceTokenLimit,
    FcmNotConfigured,
    FcmSendError,
    HttpFcmSender,
    InvalidDeviceToken,
    delete_device_token,
    fcm_configured,
    upsert_device_token,
)
from app.modules.push.models import DeviceToken, PushOutbox, PushSubscription
from app.modules.push.service import deliver_one_push, notify_rider_offer

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
TOKEN = "synthetic-fcm-token-device-1"


def _service_account_json() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "yenkopa-test",
            "client_email": "fcm@yenkopa-test.iam.gserviceaccount.com",
            "private_key": pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


def _fcm_settings() -> Settings:
    return Settings(
        _env_file=None,
        fcm_project_id="yenkopa-test",
        fcm_service_account_json=_service_account_json(),
    )


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            PushSubscription.__table__,
            DeviceToken.__table__,
            PushOutbox.__table__,
        ],
    )
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


_seq = 0


def _user(db: Session) -> User:
    global _seq
    _seq += 1
    user = User(
        id=uuid4(),
        phone_e164=f"+23324222{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.commit()
    return user


def _register(db: Session, user: User, token: str = TOKEN) -> DeviceToken:
    row = upsert_device_token(
        db, user_id=user.id, token=token, platform="android", now=NOW
    )
    db.commit()
    return row


# --- Config: fail-closed ---------------------------------------------------


def test_fcm_unset_or_incomplete_is_disabled() -> None:
    assert Settings(_env_file=None).fcm_enabled is False
    assert fcm_configured(Settings(_env_file=None)) is False
    assert (
        Settings(_env_file=None, fcm_project_id="yenkopa-test").fcm_enabled
        is False
    )
    assert (
        Settings(
            _env_file=None,
            fcm_service_account_json=_service_account_json(),
        ).fcm_enabled
        is False
    )
    assert (
        Settings(
            _env_file=None, fcm_project_id="", fcm_service_account_json=""
        ).fcm_enabled
        is False
    )
    assert DispatchConfig().fcm_enabled is False
    assert JobConfig().fcm_enabled is False


def test_fcm_valid_env_enables_and_gates_configs() -> None:
    settings = _fcm_settings()
    assert settings.fcm_enabled is True
    assert fcm_configured(settings) is True
    assert DispatchConfig.from_settings(settings).fcm_enabled is True
    assert JobConfig.from_settings(settings).fcm_enabled is True
    # FCM alone never enables the web channel, and vice versa.
    assert settings.web_push_enabled is False


def test_fcm_malformed_json_fails_loudly_without_echoing_it() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(
            _env_file=None,
            fcm_project_id="yenkopa-test",
            fcm_service_account_json="not-json-secret",
        )
    assert "not-json-secret" not in str(excinfo.value)
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            fcm_project_id="yenkopa-test",
            fcm_service_account_json=json.dumps({"client_email": "a@b.c"}),
        )


def test_sender_refuses_unconfigured_settings() -> None:
    with pytest.raises(FcmNotConfigured):
        HttpFcmSender(Settings(_env_file=None))


# --- Device tokens ----------------------------------------------------------


def test_upsert_idempotent_reassigns_and_deletes(db: Session) -> None:
    first, second = _user(db), _user(db)
    row = _register(db, first)
    assert _register(db, first).id == row.id
    moved = _register(db, second)
    assert moved.id == row.id
    assert moved.user_id == second.id
    assert len(db.scalars(select(DeviceToken)).all()) == 1
    # Only the owner can delete; delete is idempotent.
    assert delete_device_token(db, user_id=first.id, token=TOKEN) is False
    assert delete_device_token(db, user_id=second.id, token=TOKEN) is True
    db.commit()
    assert delete_device_token(db, user_id=second.id, token=TOKEN) is False


def test_upsert_rejects_invalid_token_and_platform(db: Session) -> None:
    user = _user(db)
    for token, platform in [("", "android"), ("has space", "android"),
                            (TOKEN, "windows"), ("x" * 4097, "android")]:
        with pytest.raises(InvalidDeviceToken):
            upsert_device_token(
                db, user_id=user.id, token=token, platform=platform, now=NOW
            )
        db.rollback()


def test_device_token_limit(db: Session) -> None:
    user = _user(db)
    for i in range(10):
        _register(db, user, token=f"synthetic-token-{i}")
    with pytest.raises(DeviceTokenLimit):
        upsert_device_token(
            db, user_id=user.id, token="one-too-many",
            platform="android", now=NOW,
        )


# --- API --------------------------------------------------------------------


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_device_token_api_auth_fail_closed_then_round_trip(
    client: TestClient, db: Session
) -> None:
    # Auth: same Depends(get_current_user) gate as Web Push routes.
    user = _user(db)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[push_endpoint._settings] = lambda: Settings(
        _env_file=None
    )
    config = client.get("/api/v1/push/config")
    assert config.json()["fcm_enabled"] is False
    refused = client.put(
        "/api/v1/push/device-tokens",
        json={"token": TOKEN, "platform": "android"},
    )
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "FCM_NOT_CONFIGURED"
    assert db.scalars(select(DeviceToken)).all() == []

    app.dependency_overrides[push_endpoint._settings] = _fcm_settings
    assert client.get("/api/v1/push/config").json()["fcm_enabled"] is True
    created = client.put(
        "/api/v1/push/device-tokens",
        json={"token": TOKEN, "platform": "android"},
    )
    assert created.status_code == 200
    assert created.json()["registered"] is True
    again = client.put(
        "/api/v1/push/device-tokens",
        json={"token": TOKEN, "platform": "android"},
    )
    assert again.json()["id"] == created.json()["id"]
    bad = client.put(
        "/api/v1/push/device-tokens",
        json={"token": TOKEN, "platform": "windows"},
    )
    assert bad.status_code == 422

    # Delete (logout revocation) works even if FCM is later unset.
    app.dependency_overrides[push_endpoint._settings] = lambda: Settings(
        _env_file=None
    )
    removed = client.request(
        "DELETE", "/api/v1/push/device-tokens", json={"token": TOKEN}
    )
    assert removed.json() == {"registered": False, "removed": True}
    removed_again = client.request(
        "DELETE", "/api/v1/push/device-tokens", json={"token": TOKEN}
    )
    assert removed_again.json()["removed"] is False


# --- Enqueue + delivery -----------------------------------------------------


class RecordingFcmSender:
    def __init__(self, error: FcmSendError | None = None) -> None:
        self.calls: list[dict] = []
        self.error = error

    def send(self, **kwargs) -> None:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error


def _enqueue_offer(db: Session, user: User) -> int:
    queued = notify_rider_offer(
        db,
        rider_user_id=user.id,
        offer_id=uuid4(),
        offer_expires_at=NOW + timedelta(seconds=25),
        now=NOW,
        web=False,
        fcm=True,
    )
    db.commit()
    return queued


def test_offer_enqueues_fcm_row_only_and_dedupes(db: Session) -> None:
    user = _user(db)
    device = _register(db, user)
    offer_id = uuid4()
    kwargs = dict(
        rider_user_id=user.id,
        offer_id=offer_id,
        offer_expires_at=NOW + timedelta(seconds=25),
        now=NOW,
        web=False,
        fcm=True,
    )
    assert notify_rider_offer(db, **kwargs) == 1
    db.commit()
    assert notify_rider_offer(db, **kwargs) == 0  # replay: dedupe key
    db.commit()
    rows = db.scalars(select(PushOutbox)).all()
    assert len(rows) == 1
    assert rows[0].device_token_id == device.id
    assert rows[0].subscription_id is None
    assert rows[0].event_type == "RIDER_OFFER"
    # Channel gate off: nothing enqueued, table untouched.
    assert notify_rider_offer(
        db, rider_user_id=user.id, offer_id=uuid4(),
        offer_expires_at=NOW + timedelta(seconds=25), now=NOW,
        web=False, fcm=False,
    ) == 0


def test_deliver_fcm_success(db: Session) -> None:
    user = _user(db)
    _register(db, user)
    assert _enqueue_offer(db, user) == 1
    sender = RecordingFcmSender()
    assert deliver_one_push(db, fcm_sender=sender, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    assert row.status == "SENT"
    assert sender.calls[0]["token"] == TOKEN
    assert sender.calls[0]["data"]["url"] == "/rider?tab=offers"
    assert sender.calls[0]["urgency"] == "high"


def test_deliver_fcm_unregistered_prunes_token(db: Session) -> None:
    user = _user(db)
    _register(db, user)
    _enqueue_offer(db, user)
    sender = RecordingFcmSender(
        FcmSendError("gone", status_code=404, error_code="UNREGISTERED")
    )
    assert deliver_one_push(db, fcm_sender=sender, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    assert row.status == "FAILED"
    assert "UNREGISTERED" in (row.last_error or "")
    assert db.scalars(select(DeviceToken)).all() == []


def test_deliver_fcm_without_sender_fails_closed(db: Session) -> None:
    user = _user(db)
    _register(db, user)
    _enqueue_offer(db, user)
    # Credentials removed after enqueue: row closes, token kept,
    # worker does not crash.
    assert deliver_one_push(db, sender=None, fcm_sender=None, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    assert row.status == "FAILED"
    assert row.last_error == "FcmNotConfigured"
    assert len(db.scalars(select(DeviceToken)).all()) == 1


def test_deliver_fcm_transient_error_retries(db: Session) -> None:
    user = _user(db)
    _register(db, user)
    _enqueue_offer(db, user)
    sender = RecordingFcmSender(FcmSendError("boom", status_code=503))
    assert deliver_one_push(db, fcm_sender=sender, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    # Backoff (30s) passes the 25s offer expiry: closed, not sent late.
    assert row.status == "EXPIRED"
    assert row.attempts == 1


# --- HTTP sender (fake transport) -------------------------------------------


def test_http_sender_auths_and_posts_v1_message() -> None:
    calls = []

    def transport(method, url, headers, body):
        calls.append((method, url, headers, body))
        if "oauth2" in url:
            return 200, {"access_token": "synthetic-access", "expires_in": 3600}
        return 200, {"name": "projects/yenkopa-test/messages/1"}

    sender = HttpFcmSender(_fcm_settings(), transport=transport)
    sender.send(
        token=TOKEN, title="New YenkoPa delivery offer", body="Open YenkoPa",
        data={"url": "/rider?tab=offers", "event_type": "RIDER_OFFER"},
        ttl_seconds=25, urgency="high",
    )
    assert "synthetic-access" not in repr(sender)
    assert "private_key" not in repr(sender)
    auth_call, send_call = calls
    assert auth_call[3]["grant_type"].endswith("jwt-bearer")
    assert auth_call[3]["assertion"].count(".") == 2
    assert send_call[1] == (
        "https://fcm.googleapis.com/v1/projects/yenkopa-test/messages:send"
    )
    assert send_call[2]["Authorization"] == "Bearer synthetic-access"
    message = send_call[3]["message"]
    assert message["token"] == TOKEN
    assert message["android"] == {"priority": "HIGH", "ttl": "25s"}
    assert message["data"]["url"] == "/rider?tab=offers"


def test_http_sender_parses_unregistered() -> None:
    def transport(method, url, headers, body):
        if "oauth2" in url:
            return 200, {"access_token": "synthetic-access", "expires_in": 3600}
        return 404, {
            "error": {
                "status": "NOT_FOUND",
                "details": [{"errorCode": "UNREGISTERED"}],
            }
        }

    sender = HttpFcmSender(_fcm_settings(), transport=transport)
    with pytest.raises(FcmSendError) as excinfo:
        sender.send(
            token=TOKEN, title="t", body="b", data={},
            ttl_seconds=60, urgency="normal",
        )
    assert excinfo.value.unregistered is True
    assert TOKEN not in str(excinfo.value)
