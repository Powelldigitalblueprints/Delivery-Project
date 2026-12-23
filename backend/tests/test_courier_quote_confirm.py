"""Courier quote + confirm: pricing, PIN, idempotency, auth scoping."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import courier as courier_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.codes import (
    PURPOSE_DELIVERY_PIN,
    PURPOSE_PICKUP_CODE,
    verify_code,
)
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import (
    HaversineRoadFactorProvider,
    PricingConfig,
    compute_delivery_fee_pesewas,
    compute_return_fare_pesewas,
    compute_rider_earnings_pesewas,
    compute_wait_fee_pesewas,
)
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import QuoteExpired, confirm_order, create_quote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.notifications import NotificationOutbox, decrypt_notification
from app.modules.riders.models import RiderProfile
from app.modules.tracking.models import TrackingShareLink

NOW = datetime(2026, 12, 23, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SMS_KEY = Fernet.generate_key().decode("ascii")
# Abdul's aggressive set (2026-12-23), as in settings defaults.
CONFIG = PricingConfig.from_settings(Settings())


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
        DeliveryTask.__table__,
        DeliveryEvent.__table__,
        CourierQuote.__table__,
        CourierOrder.__table__,
        NotificationOutbox.__table__,
        TrackingShareLink.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _user(db: Session, phone: str) -> User:
    user = User(
        id=uuid4(), phone_e164=phone, status="ACTIVE", created_at=NOW, updated_at=NOW
    )
    db.add(user)
    db.commit()
    return user


def _payload(**overrides) -> dict:
    payload = {
        "sender_name": "Ama Mensah",
        "sender_phone": "0241234567",
        "recipient_name": "Kojo Boateng",
        "recipient_phone": "0207654321",
        "pickup": {
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "landmark": "Near the mall",
            "ghana_post_gps": "ga-123-4567",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        "dropoff": {
            "address_text": "4 Ring Road",
            "area": "East Legon",
            "city": "Accra",
            "latitude": 5.6350,
            "longitude": -0.1550,
        },
        "package": {
            "category": "PARCEL",
            "description": "Box of books",
            "weight_kg": 2.5,
            "size_band": "MEDIUM",
            "declared_value_pesewas": 20000,
            "prohibited_items_attested": True,
            "attestation_version": "v1",
        },
        "payment_method": "COD_CASH",
        "cod_amount_pesewas": 15000,
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def client(db: Session, monkeypatch) -> Generator[TestClient, None, None]:
    settings = Settings(
        delivery_code_pepper=PEPPER,
        notification_encryption_key=SMS_KEY,
    )
    monkeypatch.setattr(courier_endpoint, "get_settings", lambda: settings)

    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _act_as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def _quote_via_api(client: TestClient, **overrides) -> dict:
    response = client.post("/api/v1/courier/quotes", json=_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


# --- Pricing math (aggressive set examples from the proposal) ---


def test_aggressive_examples():
    # 3 km -> GH₵16.00 (minimum), 8 km -> GH₵26.00, 15 km -> GH₵40.00.
    assert compute_delivery_fee_pesewas(3000, CONFIG) == 1600
    assert compute_delivery_fee_pesewas(8000, CONFIG) == 2600
    assert compute_delivery_fee_pesewas(15000, CONFIG) == 4000


def test_minimum_fare_and_rider_minimum():
    assert compute_delivery_fee_pesewas(0, CONFIG) == 1600
    # 85% of GH₵16 is GH₵13.60, so the GH₵14 rider minimum applies.
    assert compute_rider_earnings_pesewas(1600, CONFIG) == 1400
    assert compute_rider_earnings_pesewas(2600, CONFIG) == 2210
    assert compute_rider_earnings_pesewas(4000, CONFIG) == 3400


def test_wait_and_return_fare_rules():
    assert compute_wait_fee_pesewas(5, CONFIG) == 0
    assert compute_wait_fee_pesewas(15, CONFIG) == 400
    assert compute_wait_fee_pesewas(60, CONFIG) == 800  # capped
    assert compute_return_fare_pesewas(2600, 8000, CONFIG) == 2600
    assert compute_return_fare_pesewas(1600, 15000, CONFIG) == 1600  # capped


def test_distance_provider_applies_road_factor():
    estimate = HaversineRoadFactorProvider(1.3).estimate(
        pickup_latitude=5.5560,
        pickup_longitude=-0.1820,
        dropoff_latitude=5.5560,
        dropoff_longitude=-0.1820,
    )
    assert estimate.straight_line_m == 0
    assert estimate.distance_m == 0
    estimate = HaversineRoadFactorProvider(1.3).estimate(
        pickup_latitude=5.5560,
        pickup_longitude=-0.1820,
        dropoff_latitude=5.6350,
        dropoff_longitude=-0.1550,
    )
    assert estimate.distance_m == round(estimate.straight_line_m * 1.3)
    assert estimate.source == "HAVERSINE_ROAD_FACTOR"


# --- Quote + confirm over the API ---


def test_quote_snapshots_pricing_and_normalises_phones(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(client)
    assert quote["status"] == "QUOTED"
    assert quote["payment_method"] == "COD_CASH"
    assert quote["delivery_fee_payer"] == "RECIPIENT"
    assert quote["cod_amount_pesewas"] == 15000
    # Slice 7: cash-COD fee GH₵2.00 (decision D9 (settled 2026-12-23)) is collectable
    # at the door when the recipient pays the delivery fee.
    assert quote["cod_fee_pesewas"] == 200
    assert quote["total_collectable_pesewas"] == (
        15000 + quote["delivery_fee_pesewas"] + 200
    )
    snapshot = quote["pricing_snapshot"]
    assert snapshot["version"] == "aggressive-v1"
    assert snapshot["base_fare_pesewas"] == 1000
    assert snapshot["per_km_pesewas"] == 200
    assert snapshot["rider_share_percent"] == 85
    stored = db.get(CourierQuote, UUID(quote["id"]))
    assert stored.sender_phone_e164 == "+233241234567"
    assert stored.recipient_phone_e164 == "+233207654321"
    assert stored.pickup_ghana_post_gps == "GA-123-4567"
    assert stored.attested_at is not None


def test_confirm_creates_searching_task_and_codes(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(client)
    response = client.post(
        "/api/v1/courier/orders",
        json={"quote_id": quote["id"]},
        headers={"Idempotency-Key": "confirm-1"},
    )
    assert response.status_code == 201, response.text
    order = response.json()
    assert order["status"] == "SEARCHING"
    assert order["payment_state"] == "COD_DUE_ON_DELIVERY"
    assert order["reference"].startswith("PD-")
    assert len(order["pickup_code"]) == 4 and order["pickup_code"].isdigit()
    assert len(order["delivery_pin"]) == 4 and order["delivery_pin"].isdigit()
    assert order["pin_sms_enqueued"] is True

    task = db.get(DeliveryTask, UUID(order["delivery_task_id"]))
    assert task.status == "SEARCHING"
    assert task.source_type == "COURIER"
    assert str(task.source_id) == order["id"]
    assert task.searching_started_at is not None
    events = db.scalars(
        select(DeliveryEvent).where(DeliveryEvent.task_id == task.id)
    ).all()
    assert [event.to_status for event in events] == ["DRAFT_QUOTE", "SEARCHING"]

    stored = db.get(CourierOrder, UUID(order["id"]))
    # Plain codes are never stored; hashes verify against the plain values.
    assert stored.delivery_pin_hash != order["delivery_pin"]
    assert stored.pickup_code_hash != order["pickup_code"]
    assert verify_code(
        order["delivery_pin"],
        stored.delivery_pin_hash,
        purpose=PURPOSE_DELIVERY_PIN,
        order_reference=order["reference"],
        pepper=PEPPER,
    )
    assert verify_code(
        order["pickup_code"],
        stored.pickup_code_hash,
        purpose=PURPOSE_PICKUP_CODE,
        order_reference=order["reference"],
        pepper=PEPPER,
    )
    # Recipient PIN SMS is in the encrypted outbox, addressed to recipient.
    sms = db.scalar(select(NotificationOutbox))
    assert sms.recipient == "+233207654321"
    assert order["delivery_pin"] in decrypt_notification(
        sms.encrypted_payload, SMS_KEY
    )


def test_pin_generated_for_prepaid_too(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(
        client, payment_method="MOMO_PREPAID", cod_amount_pesewas=0
    )
    assert quote["delivery_fee_payer"] == "SENDER"
    assert quote["total_collectable_pesewas"] == 0
    response = client.post("/api/v1/courier/orders", json={"quote_id": quote["id"]})
    assert response.status_code == 201, response.text
    order = response.json()
    assert order["payment_state"] == "AWAITING_PREPAYMENT"
    assert len(order["delivery_pin"]) == 4


def test_confirm_idempotent_replay_returns_no_codes(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(client)
    first = client.post(
        "/api/v1/courier/orders",
        json={"quote_id": quote["id"]},
        headers={"Idempotency-Key": "confirm-1"},
    )
    replay = client.post(
        "/api/v1/courier/orders",
        json={"quote_id": quote["id"]},
        headers={"Idempotency-Key": "confirm-1"},
    )
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["delivery_pin"] is None
    assert replay.json()["pickup_code"] is None
    assert len(db.scalars(select(CourierOrder)).all()) == 1
    assert len(db.scalars(select(NotificationOutbox)).all()) == 1


def test_confirm_twice_without_key_conflicts(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(client)
    assert (
        client.post("/api/v1/courier/orders", json={"quote_id": quote["id"]}).status_code
        == 201
    )
    second = client.post("/api/v1/courier/orders", json={"quote_id": quote["id"]})
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "QUOTE_ALREADY_CONFIRMED"


def test_expired_quote_cannot_confirm(db):
    sender = _user(db, "+233241234567")
    quote = create_quote(
        db,
        customer=sender,
        payload=CourierQuoteCreate(**_payload()),
        config=CONFIG,
        now=NOW,
    )
    db.commit()
    with pytest.raises(QuoteExpired):
        confirm_order(
            db,
            customer=sender,
            quote_id=quote.id,
            pepper=PEPPER,
            now=NOW + timedelta(seconds=CONFIG.quote_ttl_seconds + 1),
        )


def test_quote_snapshot_immune_to_later_config_change(db):
    sender = _user(db, "+233241234567")
    quote = create_quote(
        db,
        customer=sender,
        payload=CourierQuoteCreate(**_payload()),
        config=CONFIG,
        now=NOW,
    )
    db.commit()
    fee_at_quote = quote.delivery_fee_pesewas
    # Confirm does not consult pricing config at all: the snapshot stands.
    result = confirm_order(
        db, customer=sender, quote_id=quote.id, pepper=PEPPER, now=NOW
    )
    db.commit()
    assert result.order.delivery_fee_pesewas == fee_at_quote
    assert result.quote.pricing_snapshot["base_fare_pesewas"] == 1000


def test_reads_never_return_codes(db, client):
    sender = _user(db, "+233241234567")
    _act_as(sender)
    quote = _quote_via_api(client)
    created = client.post(
        "/api/v1/courier/orders", json={"quote_id": quote["id"]}
    ).json()
    detail = client.get(f"/api/v1/courier/orders/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["delivery_pin"] is None
    assert detail.json()["pickup_code"] is None
    listing = client.get("/api/v1/courier/orders")
    assert [item["id"] for item in listing.json()] == [created["id"]]
    assert listing.json()[0]["delivery_pin"] is None


def test_other_customer_cannot_see_or_confirm(db, client):
    sender = _user(db, "+233241234567")
    other = _user(db, "+233200000009")
    _act_as(sender)
    quote = _quote_via_api(client)
    created = client.post(
        "/api/v1/courier/orders", json={"quote_id": quote["id"]}
    ).json()
    _act_as(other)
    assert client.get(f"/api/v1/courier/orders/{created['id']}").status_code == 404
    assert client.get("/api/v1/courier/orders").json() == []
    quote2 = _quote_via_api(client)
    _act_as(sender)
    response = client.post("/api/v1/courier/orders", json={"quote_id": quote2["id"]})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "QUOTE_NOT_FOUND"


def test_unauthenticated_is_unauthorized(client):
    def reject() -> User:
        raise HTTPException(status_code=401, detail="Authentication required")

    app.dependency_overrides[get_current_user] = reject
    assert client.post("/api/v1/courier/quotes", json=_payload()).status_code == 401
    assert client.get("/api/v1/courier/orders").status_code == 401


# --- Validation ---


def test_attestation_required(db, client):
    _act_as(_user(db, "+233241234567"))
    payload = _payload()
    payload["package"]["prohibited_items_attested"] = False
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422


def test_weight_limit_and_coords_required(db, client):
    _act_as(_user(db, "+233241234567"))
    payload = _payload()
    payload["package"]["weight_kg"] = 15.5
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422
    payload = _payload()
    del payload["pickup"]["latitude"]
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422


def test_payment_method_rules(db, client):
    _act_as(_user(db, "+233241234567"))
    # Prepaid cannot carry COD or recipient-pays.
    payload = _payload(payment_method="MOMO_PREPAID", cod_amount_pesewas=100)
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422
    payload = _payload(
        payment_method="MOMO_PREPAID",
        cod_amount_pesewas=0,
        delivery_fee_payer="RECIPIENT",
    )
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422
    # COD with sender paying the delivery fee: collectable is goods only.
    quote = _quote_via_api(client, delivery_fee_payer="SENDER")
    assert quote["total_collectable_pesewas"] == 15000


def test_leave_at_door_requires_instruction(db, client):
    _act_as(_user(db, "+233241234567"))
    payload = _payload(leave_at_door=True)
    assert client.post("/api/v1/courier/quotes", json=payload).status_code == 422
    quote = _quote_via_api(
        client,
        leave_at_door=True,
        leave_at_door_instruction="Leave with the security guard",
    )
    created = client.post("/api/v1/courier/orders", json={"quote_id": quote["id"]})
    assert created.status_code == 201
    assert created.json()["leave_at_door"] is True
    # PIN is still generated and recorded; the exception is explicit.
    assert len(created.json()["delivery_pin"]) == 4


def test_invalid_phone_rejected(db, client):
    _act_as(_user(db, "+233241234567"))
    response = client.post(
        "/api/v1/courier/quotes", json=_payload(recipient_phone="024123456")
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_PHONE"
