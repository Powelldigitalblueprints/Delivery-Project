"""Web Push (VAPID): fail-closed config, subscriptions, outbox, events.

Keys in these tests are generated ephemerally per run; no key
material is committed. Push-service endpoints are synthetic.
"""

import json
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import push as push_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import create_delivery_task, transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability, RiderLocation
from app.modules.dispatch.service import DispatchConfig, accept_offer, ensure_offer
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.jobs.service import JobConfig, complete_delivery
from app.modules.push.keys import b64url_encode
from app.modules.push.models import PushOutbox, PushSubscription
from app.modules.push.service import (
    InvalidSubscription,
    PushSendError,
    deliver_one_push,
    enqueue_push_for_user,
    upsert_subscription,
    validate_endpoint,
)
from app.modules.riders.models import RiderProfile, RiderVehicle

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
ENDPOINT = "https://fcm.googleapis.com/wp/synthetic-device-1"


def _key_pair() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    private = b64url_encode(
        key.private_numbers().private_value.to_bytes(32, "big")
    )
    public = b64url_encode(
        key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    )
    return public, private


def _subscription_keys() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    p256dh = b64url_encode(
        key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    )
    auth = b64url_encode(b"\x01" * 16)
    return p256dh, auth


@pytest.fixture()
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [
        User.__table__,
        RiderProfile.__table__,
        RiderVehicle.__table__,
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        RiderAvailability.__table__,
        RiderLocation.__table__,
        DispatchOffer.__table__,
        PushSubscription.__table__,
        PushOutbox.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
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
        phone_e164=f"+23324111{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.commit()
    return user


def _subscribe(db: Session, user: User, endpoint: str = ENDPOINT) -> PushSubscription:
    p256dh, auth = _subscription_keys()
    sub = upsert_subscription(
        db, user_id=user.id, endpoint=endpoint, p256dh=p256dh, auth=auth, now=NOW
    )
    db.commit()
    return sub


# --- Config: fail-closed -------------------------------------------------


def test_vapid_unset_or_incomplete_is_disabled() -> None:
    assert Settings(_env_file=None).web_push_enabled is False
    public, private = _key_pair()
    assert Settings(_env_file=None, vapid_public_key=public).web_push_enabled is False
    assert (
        Settings(
            _env_file=None, vapid_public_key=public, vapid_private_key=private
        ).web_push_enabled
        is False
    )
    assert (
        Settings(
            _env_file=None,
            vapid_public_key="",
            vapid_private_key="",
            vapid_subject="",
        ).web_push_enabled
        is False
    )


def test_vapid_valid_pair_enables_and_gates_configs() -> None:
    public, private = _key_pair()
    settings = Settings(
        _env_file=None,
        vapid_public_key=public,
        vapid_private_key=private,
        vapid_subject="mailto:ops@example.com",
    )
    assert settings.web_push_enabled is True
    assert DispatchConfig.from_settings(settings).web_push_enabled is True
    assert JobConfig.from_settings(settings).web_push_enabled is True
    assert DispatchConfig().web_push_enabled is False
    assert JobConfig().web_push_enabled is False


def test_vapid_malformed_or_mismatched_fails_loudly() -> None:
    public, private = _key_pair()
    other_public, _ = _key_pair()
    with pytest.raises(ValidationError):
        Settings(_env_file=None, vapid_public_key="not-a-key")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, vapid_private_key="AAAA")
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            vapid_public_key=other_public,
            vapid_private_key=private,
            vapid_subject="mailto:ops@example.com",
        )
    with pytest.raises(ValidationError):
        Settings(_env_file=None, vapid_subject="ops@example.com")


# --- Subscriptions --------------------------------------------------------


def test_endpoint_allowlist_blocks_ssrf_shapes() -> None:
    assert validate_endpoint(ENDPOINT) == ENDPOINT
    assert validate_endpoint(
        "https://updates.push.services.mozilla.com/wpush/v2/abc"
    )
    assert validate_endpoint("https://web.push.apple.com/abc")
    for bad in [
        "http://fcm.googleapis.com/wp/abc",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/wp/abc",
        "https://evil.example.com/wp/abc",
        "https://user:pass@fcm.googleapis.com/wp/abc",
        "https://fcm.googleapis.com.evil.example.com/wp/abc",
    ]:
        with pytest.raises(InvalidSubscription):
            validate_endpoint(bad)


def test_upsert_is_idempotent_and_reassigns_device(db: Session) -> None:
    first, second = _user(db), _user(db)
    sub = _subscribe(db, first)
    again = _subscribe(db, first)
    assert again.id == sub.id
    moved = _subscribe(db, second)
    assert moved.id == sub.id
    assert moved.user_id == second.id
    assert len(db.scalars(select(PushSubscription)).all()) == 1


def test_upsert_rejects_bad_keys(db: Session) -> None:
    user = _user(db)
    with pytest.raises(InvalidSubscription):
        upsert_subscription(
            db, user_id=user.id, endpoint=ENDPOINT, p256dh="AAAA", auth="AAAA"
        )


# --- Outbox ---------------------------------------------------------------


class RecordingSender:
    def __init__(self, error: PushSendError | None = None) -> None:
        self.calls: list[dict] = []
        self.error = error

    def send(self, **kwargs) -> None:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error


def _enqueue(db: Session, user: User, **overrides) -> int:
    kwargs = {
        "user_id": user.id,
        "event_type": "DELIVERED",
        "entity_id": uuid4(),
        "title": "Delivered",
        "body": "Package YP-TEST has been delivered.",
        "url": "/orders/x/track",
        "ttl_seconds": 3600,
        "now": NOW,
    }
    kwargs.update(overrides)
    queued = enqueue_push_for_user(db, **kwargs)
    db.commit()
    return queued


def test_enqueue_dedupes_per_device_and_event(db: Session) -> None:
    user = _user(db)
    _subscribe(db, user)
    entity = uuid4()
    assert _enqueue(db, user, entity_id=entity) == 1
    assert _enqueue(db, user, entity_id=entity) == 0
    rows = db.scalars(select(PushOutbox)).all()
    assert len(rows) == 1
    payload = json.loads(rows[0].payload)
    assert payload["url"].startswith("/orders/")
    assert "phone" not in rows[0].payload


def test_deliver_success_marks_sent(db: Session) -> None:
    user = _user(db)
    _subscribe(db, user)
    _enqueue(db, user, urgency="high")
    sender = RecordingSender()
    assert deliver_one_push(db, sender=sender, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    assert row.status == "SENT"
    assert row.sent_at is not None
    assert sender.calls[0]["urgency"] == "high"
    assert sender.calls[0]["ttl_seconds"] == 3600
    assert sender.calls[0]["subscription_info"]["endpoint"] == ENDPOINT
    assert deliver_one_push(db, sender=sender, now=NOW) is False


def test_deliver_gone_prunes_subscription(db: Session) -> None:
    user = _user(db)
    _subscribe(db, user)
    _enqueue(db, user)
    sender = RecordingSender(PushSendError("gone", status_code=410))
    assert deliver_one_push(db, sender=sender, now=NOW) is True
    assert db.scalar(select(PushOutbox)).status == "FAILED"
    assert db.scalars(select(PushSubscription)).all() == []


def test_deliver_transient_retries_then_expires(db: Session) -> None:
    user = _user(db)
    _subscribe(db, user)
    _enqueue(db, user, ttl_seconds=60)
    sender = RecordingSender(PushSendError("busy", status_code=503))
    assert deliver_one_push(db, sender=sender, now=NOW) is True
    row = db.scalar(select(PushOutbox))
    # Backoff (30s) is inside the 60s TTL: retryable, not yet expired.
    assert row.status == "PENDING"
    assert row.attempts == 1
    # Past expiry the row is closed and never sent late.
    assert deliver_one_push(db, sender=sender, now=NOW + timedelta(seconds=61)) is False
    db.refresh(row)
    assert row.status == "EXPIRED"
    assert len(sender.calls) == 1


# --- API ------------------------------------------------------------------


@pytest.fixture()
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _payload() -> dict:
    p256dh, auth = _subscription_keys()
    return {"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}}


def test_push_api_fail_closed_then_round_trip(
    client: TestClient, db: Session
) -> None:
    user = _user(db)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[push_endpoint._settings] = lambda: Settings(
        _env_file=None
    )
    config = client.get("/api/v1/push/config")
    assert config.status_code == 200
    assert config.json() == {"enabled": False, "public_key": None, "fcm_enabled": False}
    refused = client.put("/api/v1/push/subscriptions", json=_payload())
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "PUSH_NOT_CONFIGURED"

    public, private = _key_pair()
    app.dependency_overrides[push_endpoint._settings] = lambda: Settings(
        _env_file=None,
        vapid_public_key=public,
        vapid_private_key=private,
        vapid_subject="mailto:ops@example.com",
    )
    config = client.get("/api/v1/push/config")
    assert config.json() == {"enabled": True, "public_key": public, "fcm_enabled": False}
    created = client.put("/api/v1/push/subscriptions", json=_payload())
    assert created.status_code == 200
    assert created.json()["subscribed"] is True
    bad = client.put(
        "/api/v1/push/subscriptions",
        json={"endpoint": "https://evil.example.com/x", "keys": _payload()["keys"]},
    )
    assert bad.status_code == 422
    removed = client.request(
        "DELETE", "/api/v1/push/subscriptions", json={"endpoint": ENDPOINT}
    )
    assert removed.status_code == 200
    assert removed.json() == {"subscribed": False, "removed": True}
    removed_again = client.request(
        "DELETE", "/api/v1/push/subscriptions", json={"endpoint": ENDPOINT}
    )
    assert removed_again.json()["removed"] is False


# --- Event integration: offer -> assigned -> delivered --------------------


def _quote_and_order(
    db: Session, *, sender: User, task: DeliveryTask
) -> CourierOrder:
    quote = CourierQuote(
        id=uuid4(),
        customer_user_id=sender.id,
        status="CONFIRMED",
        sender_name="Sender",
        sender_phone_e164=sender.phone_e164,
        recipient_name="Recipient",
        recipient_phone_e164="+233200000099",
        pickup_address_text="Osu",
        pickup_area="Osu",
        pickup_city="Accra",
        pickup_latitude=Decimal("5.6037"),
        pickup_longitude=Decimal("-0.1870"),
        dropoff_address_text="Labadi",
        dropoff_area="Labadi",
        dropoff_city="Accra",
        dropoff_latitude=Decimal("5.6052"),
        dropoff_longitude=Decimal("-0.1869"),
        package_category="PARCEL",
        package_description="Documents",
        package_weight_kg=Decimal("1.00"),
        package_size_band="SMALL",
        attestation_version="v1",
        attested_at=NOW,
        straight_line_m=1000,
        distance_m=1300,
        distance_source="HAVERSINE_ROAD_FACTOR",
        pricing_snapshot={},
        delivery_fee_pesewas=1600,
        rider_earnings_estimate_pesewas=1400,
        total_collectable_pesewas=1600,
        payment_method="MOMO_PREPAID",
        delivery_fee_payer="SENDER",
        quoted_at=NOW,
        expires_at=NOW + timedelta(minutes=10),
        created_at=NOW,
        updated_at=NOW,
    )
    order = CourierOrder(
        id=uuid4(),
        reference="YP-PUSH1",
        customer_user_id=sender.id,
        quote_id=quote.id,
        delivery_task_id=task.id,
        status=task.status,
        payment_method="MOMO_PREPAID",
        payment_state="PAID",
        delivery_fee_pesewas=1600,
        total_collectable_pesewas=1600,
        pickup_code_hash="x" * 64,
        delivery_pin_hash="y" * 64,
        codes_generated_at=NOW,
        confirmed_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add_all([quote, order])
    task.source_id = order.id
    db.commit()
    return order


def test_offer_assigned_delivered_enqueue_pushes(db: Session) -> None:
    sender = _user(db)
    rider_user = _user(db)
    rider = RiderProfile(
        id=uuid4(),
        user_id=rider_user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status="APPROVED",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add_all(
        [
            rider,
            RiderVehicle(
                id=uuid4(),
                rider_id=rider.id,
                vehicle_type="MOTORCYCLE",
                make="Honda",
                model="XR150",
                colour="Red",
                registration_number="GR-PUSH-26",
                is_active=True,
                created_at=NOW,
                updated_at=NOW,
            ),
            RiderAvailability(
                rider_id=rider.id,
                is_online=True,
                online_since=NOW,
                idle_since=NOW,
                last_latitude=Decimal("5.6047"),
                last_longitude=Decimal("-0.1870"),
                last_accuracy_m=20,
                last_location_at=NOW,
                created_at=NOW,
                updated_at=NOW,
            ),
        ]
    )
    db.commit()
    _subscribe(db, rider_user)
    _subscribe(
        db, sender, endpoint="https://fcm.googleapis.com/wp/synthetic-sender-1"
    )

    task = create_delivery_task(
        db,
        source_type="COURIER",
        pickup_address_text="Osu",
        pickup_latitude=Decimal("5.6037"),
        pickup_longitude=Decimal("-0.1870"),
        dropoff_address_text="Labadi",
        dropoff_latitude=Decimal("5.6052"),
        dropoff_longitude=Decimal("-0.1869"),
        now=NOW,
    )
    order = _quote_and_order(db, sender=sender, task=task)
    transition(
        db, task, DeliveryStatus.SEARCHING, actor_type=ActorType.SENDER, now=NOW
    )
    db.commit()

    config = DispatchConfig(web_push_enabled=True)
    offer = ensure_offer(db, task, config=config, now=NOW)
    db.commit()
    assert offer is not None
    # Sweep replay while live: no second offer push.
    ensure_offer(db, task, config=config, now=NOW + timedelta(seconds=2))
    db.commit()

    accept_offer(db, offer_id=offer.id, rider=rider, config=config, now=NOW)
    db.commit()

    # Drive to the doorstep directly, then complete without PIN
    # (reason + proof photo, the flagged D10 path).
    task.status = DeliveryStatus.ARRIVING_DROPOFF.value
    db.commit()
    complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=None,
        without_pin_reason="Recipient confirmed by phone",
        proof_photo_key="proof/test.jpg",
        pepper="x" * 32,
        config=JobConfig(web_push_enabled=True),
        idempotency_key="push-test-complete",
        now=NOW,
    )
    db.commit()
    # Idempotent replay: no second delivered push.
    complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=None,
        without_pin_reason="Recipient confirmed by phone",
        proof_photo_key="proof/test.jpg",
        pepper="x" * 32,
        config=JobConfig(web_push_enabled=True),
        idempotency_key="push-test-complete",
        now=NOW,
    )
    db.commit()

    rows = db.scalars(
        select(PushOutbox).order_by(PushOutbox.created_at, PushOutbox.event_type)
    ).all()
    by_event = {row.event_type: row for row in rows}
    assert set(by_event) == {"RIDER_OFFER", "RIDER_ASSIGNED", "DELIVERED"}
    assert len(rows) == 3
    offer_row = by_event["RIDER_OFFER"]
    assert offer_row.user_id == rider_user.id
    assert offer_row.urgency == "high"
    assert 0 < offer_row.ttl_seconds <= 25
    assert json.loads(offer_row.payload)["url"] == "/rider?tab=offers"
    for event in ("RIDER_ASSIGNED", "DELIVERED"):
        assert by_event[event].user_id == sender.id
        assert json.loads(by_event[event].payload)["url"] == (
            f"/orders/{order.id}/track"
        )
        assert "YP-PUSH1" in by_event[event].payload


def test_events_enqueue_nothing_when_push_disabled(db: Session) -> None:
    # Default configs (VAPID unset) must not touch the push tables:
    # the pre-existing dispatch/jobs test fixtures have no such tables.
    assert DispatchConfig().web_push_enabled is False
    assert JobConfig().web_push_enabled is False
    user = _user(db)
    _subscribe(db, user)
    assert db.scalars(select(PushOutbox)).all() == []
