"""Rider job flow: codes, D10 exception, D7 reveals, D2 cancel fee (slice 5)."""

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import jobs as jobs_endpoint
from app.core.config import Settings
from app.core.database import Base, get_db
from app.main import app
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.courier.service import confirm_order, create_quote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import transition
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.dispatch.models import DispatchOffer, RiderAvailability, RiderLocation
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.notifications import NotificationOutbox
from app.modules.jobs.models import ContactReveal
from app.modules.jobs.service import (
    CodeLocked,
    JobConfig,
    JobError,
    NotAssignedRider,
    PinMismatch,
    WaitNotElapsed,
    arrive_dropoff,
    arrive_pickup,
    cancel_order,
    complete_delivery,
    confirm_pickup,
    depart,
    get_job,
    request_return,
    return_complete,
    unable_to_deliver,
)
from app.modules.money.models import CodCollection
from app.modules.riders.models import RiderProfile, RiderVehicle
from app.modules.tracking.models import TrackingShareLink

NOW = datetime(2026, 12, 23, tzinfo=UTC)
PEPPER = "test-delivery-code-pepper-at-least-32-bytes"
SMS_KEY = Fernet.generate_key().decode("ascii")
CONFIG = JobConfig()
_seq = 0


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
        NotificationOutbox.__table__,
        RiderAvailability.__table__,
        RiderLocation.__table__,
        DispatchOffer.__table__,
        ContactReveal.__table__,
        TrackingShareLink.__table__,
        CodCollection.__table__,
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _user(db: Session) -> User:
    global _seq
    _seq += 1
    user = User(
        id=uuid4(),
        phone_e164=f"+23324100{_seq:04d}",
        status="ACTIVE",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _rider(db: Session) -> RiderProfile:
    user = _user(db)
    rider = RiderProfile(
        id=uuid4(),
        user_id=user.id,
        first_name="Kojo",
        last_name="Mensah",
        date_of_birth=date(1995, 1, 1),
        emergency_contact_name="Ama Mensah",
        emergency_contact_phone_e164="+233200000001",
        status="APPROVED",
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(rider)
    db.flush()
    return rider


def _order(db: Session, *, assign_to: RiderProfile | None = None):
    sender = _user(db)
    payload = CourierQuoteCreate(
        sender_name="Ama Mensah",
        sender_phone="0241234567",
        recipient_name="Kojo Boateng",
        recipient_phone="0207654321",
        pickup={
            "address_text": "12 Oxford Street",
            "area": "Osu",
            "city": "Accra",
            "latitude": 5.5560,
            "longitude": -0.1820,
        },
        dropoff={
            "address_text": "4 Ring Road",
            "area": "East Legon",
            "city": "Accra",
            "latitude": 5.6350,
            "longitude": -0.1550,
        },
        package={
            "category": "PARCEL",
            "description": "Box of books",
            "weight_kg": 2.5,
            "size_band": "MEDIUM",
            "prohibited_items_attested": True,
            "attestation_version": "v1",
        },
        payment_method="COD_CASH",
        cod_amount_pesewas=15000,
    )
    quote = create_quote(
        db,
        customer=sender,
        payload=payload,
        config=PricingConfig.from_settings(Settings()),
        now=NOW,
    )
    result = confirm_order(
        db, customer=sender, quote_id=quote.id, pepper=PEPPER, now=NOW
    )
    db.flush()
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    if assign_to is not None:
        transition(
            db,
            task,
            DeliveryStatus.ASSIGNED,
            actor_type=ActorType.RIDER,
            actor_user_id=assign_to.user_id,
            actor_rider_id=assign_to.id,
            assigned_rider_id=assign_to.id,
            now=NOW,
        )
        result.order.status = task.status
    db.commit()
    return sender, result, task


def _to_dropoff(db: Session, rider: RiderProfile, result, task) -> None:
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    confirm_pickup(
        db,
        task_id=task.id,
        rider=rider,
        code=result.pickup_code,
        pepper=PEPPER,
        config=CONFIG,
        now=NOW,
    )
    depart(db, task_id=task.id, rider=rider, now=NOW)
    arrive_dropoff(db, task_id=task.id, rider=rider, now=NOW)
    db.commit()


def test_happy_path_end_to_end_with_pin(db: Session) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db, assign_to=rider)
    _to_dropoff(db, rider, result, task)
    ctx = complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=result.delivery_pin,
        without_pin_reason=None,
        proof_photo_key=None,
        pepper=PEPPER,
        config=CONFIG,
        sms_encryption_key=SMS_KEY,
        now=NOW + timedelta(minutes=30),
    )
    db.commit()
    assert ctx.task.status == "DELIVERED"
    assert ctx.task.proof_type == "PIN"
    assert ctx.order.status == "DELIVERED"  # mirror kept in step
    sms = db.scalars(select(NotificationOutbox)).all()
    assert len(sms) == 2  # sender + recipient delivered SMS


def test_wrong_rider_forbidden_and_reveal_logged(db: Session) -> None:
    rider, other = _rider(db), _rider(db)
    _sender, _result, task = _order(db, assign_to=rider)
    with pytest.raises(NotAssignedRider):
        get_job(db, task_id=task.id, rider=other)
    with pytest.raises(NotAssignedRider):
        arrive_pickup(db, task_id=task.id, rider=other, now=NOW)
    ctx = get_job(db, task_id=task.id, rider=rider)
    db.commit()
    assert ctx.quote.recipient_phone_e164.startswith("+233")
    reveals = db.scalars(select(ContactReveal)).all()
    assert len(reveals) == 1
    assert reveals[0].viewer_role == "RIDER"
    assert "recipient_phone" in reveals[0].revealed_fields


def test_pin_attempts_cap_and_lock(db: Session) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db, assign_to=rider)
    _to_dropoff(db, rider, result, task)
    wrong = "0000" if result.delivery_pin != "0000" else "1111"
    for _ in range(CONFIG.code_max_attempts):
        with pytest.raises(PinMismatch):
            complete_delivery(
                db,
                task_id=task.id,
                rider=rider,
                pin=wrong,
                without_pin_reason=None,
                proof_photo_key=None,
                pepper=PEPPER,
                config=CONFIG,
                now=NOW,
            )
        db.commit()  # persist_changes: counted attempt survives
    order = db.get(CourierOrder, result.order.id)
    assert order.delivery_pin_attempts == CONFIG.code_max_attempts
    assert order.delivery_pin_locked_at is not None
    with pytest.raises(CodeLocked):
        complete_delivery(
            db,
            task_id=task.id,
            rider=rider,
            pin=result.delivery_pin,
            without_pin_reason=None,
            proof_photo_key=None,
            pepper=PEPPER,
            config=CONFIG,
            now=NOW,
        )


def test_without_pin_requires_photo_and_reason_and_is_flagged(db: Session) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db, assign_to=rider)
    _to_dropoff(db, rider, result, task)
    with pytest.raises(JobError):
        complete_delivery(
            db,
            task_id=task.id,
            rider=rider,
            pin=None,
            without_pin_reason="Recipient lost PIN",
            proof_photo_key=None,
            pepper=PEPPER,
            config=CONFIG,
            now=NOW,
        )
    db.rollback()
    ctx = complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=None,
        without_pin_reason="Recipient lost PIN, ID checked",
        proof_photo_key="proof/abc.jpg",
        pepper=PEPPER,
        config=CONFIG,
        now=NOW,
    )
    db.commit()
    assert ctx.task.status == "DELIVERED"
    assert ctx.task.proof_type == "WITHOUT_PIN"
    event = db.scalar(
        select(DeliveryEvent).where(
            DeliveryEvent.task_id == task.id,
            DeliveryEvent.to_status == "DELIVERED",
        )
    )
    assert event.reason == "Recipient lost PIN, ID checked"


def test_unable_wait_timer_then_return_flow(db: Session) -> None:
    rider = _rider(db)
    sender, result, task = _order(db, assign_to=rider)
    _to_dropoff(db, rider, result, task)
    with pytest.raises(WaitNotElapsed):
        unable_to_deliver(
            db,
            task_id=task.id,
            rider=rider,
            reason="Recipient absent",
            contact_attempts=2,
            config=CONFIG,
            now=NOW + timedelta(minutes=2),
        )
    db.rollback()
    ctx = unable_to_deliver(
        db,
        task_id=task.id,
        rider=rider,
        reason="Recipient absent",
        contact_attempts=2,
        config=CONFIG,
        now=NOW + timedelta(minutes=6),
    )
    db.commit()
    assert ctx.task.status == "UNABLE_TO_DELIVER"
    ctx = request_return(db, order_id=result.order.id, sender=sender, now=NOW)
    db.commit()
    assert ctx.task.status == "RETURNING"
    ctx = return_complete(
        db,
        task_id=task.id,
        rider=rider,
        code=result.pickup_code,
        pepper=PEPPER,
        config=CONFIG,
        now=NOW + timedelta(minutes=20),
    )
    db.commit()
    assert ctx.task.status == "RETURNED"
    assert ctx.task.proof_type == "RETURN_CODE"
    assert ctx.order.status == "RETURNED"


def test_cancel_fee_stages(db: Session) -> None:
    # Free before assignment.
    sender, result, _task = _order(db)
    ctx = cancel_order(db, order_id=result.order.id, sender=sender, now=NOW)
    db.commit()
    assert ctx.task.status == "CANCELLED_BY_SENDER"
    assert ctx.order.cancel_fee_pesewas == 0
    assert ctx.order.cancel_fee_state == "NONE"

    # GH₵8 recorded once a rider is en route (aggressive set snapshot).
    rider = _rider(db)
    sender2, result2, task2 = _order(db, assign_to=rider)
    arrive_pickup(db, task_id=task2.id, rider=rider, now=NOW)
    db.commit()
    ctx = cancel_order(
        db, order_id=result2.order.id, sender=sender2, reason="Changed mind", now=NOW
    )
    db.commit()
    assert ctx.order.cancel_fee_pesewas == 800
    assert ctx.order.cancel_fee_state == "RECORDED_UNPAID"
    assert ctx.order.status == "CANCELLED_BY_SENDER"


def test_cancel_after_pickup_refused(db: Session) -> None:
    rider = _rider(db)
    sender, result, task = _order(db, assign_to=rider)
    arrive_pickup(db, task_id=task.id, rider=rider, now=NOW)
    confirm_pickup(
        db,
        task_id=task.id,
        rider=rider,
        code=result.pickup_code,
        pepper=PEPPER,
        config=CONFIG,
        now=NOW,
    )
    db.commit()
    with pytest.raises(JobError):
        cancel_order(db, order_id=result.order.id, sender=sender, now=NOW)


def test_idempotent_transitions(db: Session) -> None:
    rider = _rider(db)
    _sender, result, task = _order(db, assign_to=rider)
    arrive_pickup(
        db, task_id=task.id, rider=rider, idempotency_key="arrive-1", now=NOW
    )
    db.commit()
    ctx = arrive_pickup(
        db, task_id=task.id, rider=rider, idempotency_key="arrive-1", now=NOW
    )
    db.commit()
    assert ctx.task.status == "ARRIVING_PICKUP"
    events = db.scalars(
        select(DeliveryEvent).where(DeliveryEvent.task_id == task.id)
    ).all()
    assert [e.to_status for e in events].count("ARRIVING_PICKUP") == 1
    # Complete replay does not re-verify the PIN or double-deliver.
    confirm_pickup(
        db,
        task_id=task.id,
        rider=rider,
        code=result.pickup_code,
        pepper=PEPPER,
        config=CONFIG,
        now=NOW,
    )
    depart(db, task_id=task.id, rider=rider, now=NOW)
    arrive_dropoff(db, task_id=task.id, rider=rider, now=NOW)
    complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin=result.delivery_pin,
        without_pin_reason=None,
        proof_photo_key=None,
        pepper=PEPPER,
        config=CONFIG,
        idempotency_key="complete-1",
        now=NOW,
    )
    db.commit()
    ctx = complete_delivery(
        db,
        task_id=task.id,
        rider=rider,
        pin="9999",
        without_pin_reason=None,
        proof_photo_key=None,
        pepper=PEPPER,
        config=CONFIG,
        idempotency_key="complete-1",
        now=NOW,
    )
    db.commit()
    assert ctx.task.status == "DELIVERED"
    assert db.get(CourierOrder, result.order.id).delivery_pin_attempts == 0


def test_job_endpoint_reveals_only_to_assigned_rider(db: Session, monkeypatch) -> None:
    rider, other = _rider(db), _rider(db)
    _sender, _result, task = _order(db, assign_to=rider)
    settings = Settings(delivery_code_pepper=PEPPER, notification_encryption_key=SMS_KEY)
    monkeypatch.setattr(jobs_endpoint, "get_settings", lambda: settings)

    def override_db() -> Generator[Session, None, None]:
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(app)
        app.dependency_overrides[get_current_user] = lambda: db.get(User, other.user_id)
        response = client.get(f"/api/v1/deliveries/{task.id}/job")
        assert response.status_code == 403, response.text
        assert "phone" not in response.text
        app.dependency_overrides[get_current_user] = lambda: db.get(User, rider.user_id)
        response = client.get(f"/api/v1/deliveries/{task.id}/job")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["recipient"]["phone_e164"].startswith("+233")
        assert body["status"] == "ASSIGNED"
    finally:
        app.dependency_overrides.clear()
