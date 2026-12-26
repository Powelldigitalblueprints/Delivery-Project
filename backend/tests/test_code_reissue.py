"""Sender code reissue: old codes die, limits, audit, SMS, ownership."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.database import Base
from app.modules.courier.codes import (
    PURPOSE_DELIVERY_PIN,
    PURPOSE_PICKUP_CODE,
    verify_code,
)
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import (
    CodeReissueCooldown,
    CodeReissueLimitExceeded,
    OrderNotActive,
    OrderNotFound,
    confirm_order,
    create_quote,
    reissue_codes,
)
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.identity.models import User
from app.modules.identity.notifications import NotificationOutbox, decrypt_notification
from app.modules.riders.models import RiderProfile
from app.modules.tracking.models import TrackingShareLink

NOW = datetime(2026, 12, 26, 22, 30, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SMS_KEY = Fernet.generate_key().decode("ascii")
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


def _confirmed(db: Session):
    user = User(
        id=uuid4(),
        phone_e164="+233241234567",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.commit()
    payload = CourierQuoteCreate.model_validate(
        {
            "sender_name": "Ama Mensah",
            "sender_phone": "0241234567",
            "recipient_name": "Kojo Boateng",
            "recipient_phone": "0207654321",
            "pickup": {
                "address_text": "12 Oxford Street",
                "area": "Teshie",
                "city": "Accra",
                "latitude": 5.588,
                "longitude": -0.108,
            },
            "dropoff": {
                "address_text": "4 Ring Road",
                "area": "Nungua",
                "city": "Accra",
                "latitude": 5.603,
                "longitude": -0.083,
            },
            "package": {
                "category": "PARCEL",
                "description": "Box",
                "weight_kg": 1.0,
                "size_band": "SMALL",
                "declared_value_pesewas": 5000,
                "prohibited_items_attested": True,
                "attestation_version": "v1",
            },
            "payment_method": "COD_CASH",
            "cod_amount_pesewas": 5000,
        }
    )
    quote = create_quote(db, customer=user, payload=payload, config=CONFIG, now=NOW)
    result = confirm_order(
        db, customer=user, quote_id=quote.id, pepper=PEPPER, now=NOW
    )
    db.commit()
    return user, result


def test_reissue_invalidates_old_resets_locks_audits_and_sms(db: Session) -> None:
    user, confirmed = _confirmed(db)
    order = confirmed.order
    order.pickup_code_attempts = 5
    order.delivery_pin_attempts = 5
    order.pickup_code_locked_at = NOW
    order.delivery_pin_locked_at = NOW
    db.commit()

    result = reissue_codes(
        db,
        customer=user,
        order_id=order.id,
        pepper=PEPPER,
        sms_encryption_key=SMS_KEY,
        now=NOW + timedelta(minutes=5),
    )
    db.commit()

    assert result.pickup_code != confirmed.pickup_code
    assert result.delivery_pin != confirmed.delivery_pin
    assert not verify_code(
        confirmed.pickup_code,
        purpose=PURPOSE_PICKUP_CODE,
        order_reference=order.reference,
        pepper=PEPPER,
        stored_hash=order.pickup_code_hash,
    )
    assert verify_code(
        result.pickup_code,
        purpose=PURPOSE_PICKUP_CODE,
        order_reference=order.reference,
        pepper=PEPPER,
        stored_hash=order.pickup_code_hash,
    )
    assert verify_code(
        result.delivery_pin,
        purpose=PURPOSE_DELIVERY_PIN,
        order_reference=order.reference,
        pepper=PEPPER,
        stored_hash=order.delivery_pin_hash,
    )
    assert order.pickup_code_attempts == 0
    assert order.delivery_pin_attempts == 0
    assert order.pickup_code_locked_at is None
    assert order.delivery_pin_locked_at is None
    assert order.codes_reissue_count == 1
    assert result.reissues_remaining == 2
    assert result.pin_sms_enqueued is True

    event = db.scalar(
        select(DeliveryEvent).where(
            DeliveryEvent.task_id == order.delivery_task_id,
            DeliveryEvent.reason.like("%reissued%"),
        )
    )
    assert event is not None
    assert event.actor_type == "SENDER"
    assert event.event_metadata == {"action": "codes_reissued", "reissue_count": 1}
    assert result.delivery_pin not in str(event.event_metadata)

    sms = db.scalars(select(NotificationOutbox)).all()
    assert len(sms) == 1
    body = decrypt_notification(sms[0].encrypted_payload, SMS_KEY)
    assert result.delivery_pin in body
    assert "old PIN no longer works" in body


def test_reissue_cooldown_and_limit(db: Session) -> None:
    user, confirmed = _confirmed(db)
    order = confirmed.order
    reissue_codes(db, customer=user, order_id=order.id, pepper=PEPPER, now=NOW)
    db.commit()
    with pytest.raises(CodeReissueCooldown):
        reissue_codes(
            db,
            customer=user,
            order_id=order.id,
            pepper=PEPPER,
            now=NOW + timedelta(seconds=30),
        )
    db.rollback()
    for minutes in (2, 4):
        reissue_codes(
            db,
            customer=user,
            order_id=order.id,
            pepper=PEPPER,
            now=NOW + timedelta(minutes=minutes),
        )
        db.commit()
    with pytest.raises(CodeReissueLimitExceeded):
        reissue_codes(
            db,
            customer=user,
            order_id=order.id,
            pepper=PEPPER,
            now=NOW + timedelta(minutes=10),
        )


def test_reissue_other_sender_and_terminal_order_refused(db: Session) -> None:
    user, confirmed = _confirmed(db)
    other = User(
        id=uuid4(),
        phone_e164="+233207654321",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(other)
    db.commit()
    with pytest.raises(OrderNotFound):
        reissue_codes(
            db, customer=other, order_id=confirmed.order.id, pepper=PEPPER, now=NOW
        )
    task = db.get(DeliveryTask, confirmed.order.delivery_task_id)
    task.status = "DELIVERED"
    db.commit()
    with pytest.raises(OrderNotActive):
        reissue_codes(
            db, customer=user, order_id=confirmed.order.id, pepper=PEPPER, now=NOW
        )
