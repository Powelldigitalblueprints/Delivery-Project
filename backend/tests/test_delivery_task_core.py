"""Delivery task core: state machine, guards, events, idempotency."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import (
    GuardViolation,
    IdempotencyConflict,
    InvalidTransition,
    TransitionConflict,
    create_delivery_task,
    transition,
)
from app.modules.deliveries.state_machine import ActorType, DeliveryStatus
from app.modules.identity.models import User
from app.modules.riders.models import RiderProfile

NOW = datetime(2026, 12, 23, tzinfo=UTC)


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
    ]
    Base.metadata.create_all(engine, tables=tables)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _rider(db: Session, phone: str) -> RiderProfile:
    user = User(
        id=uuid4(), phone_e164=phone, status="ACTIVE", created_at=NOW, updated_at=NOW
    )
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
    db.add_all([user, rider])
    db.commit()
    return rider


def _task(db: Session) -> DeliveryTask:
    task = create_delivery_task(db, source_type="COURIER", now=NOW)
    db.commit()
    return task


def _searching(db: Session) -> DeliveryTask:
    task = _task(db)
    transition(db, task, DeliveryStatus.SEARCHING, actor_type=ActorType.SENDER, now=NOW)
    db.commit()
    return task


def _assigned(db: Session, rider: RiderProfile) -> DeliveryTask:
    task = _searching(db)
    transition(
        db,
        task,
        DeliveryStatus.ASSIGNED,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        assigned_rider_id=rider.id,
        now=NOW,
    )
    db.commit()
    return task


def _events(db: Session, task: DeliveryTask) -> list[DeliveryEvent]:
    return list(
        db.scalars(
            select(DeliveryEvent)
            .where(DeliveryEvent.task_id == task.id)
            .order_by(DeliveryEvent.seq)
        )
    )


def test_create_task_starts_as_draft_quote_with_event(db: Session) -> None:
    task = _task(db)
    assert task.status == "DRAFT_QUOTE"
    assert task.version == 0
    events = _events(db, task)
    assert len(events) == 1
    assert events[0].from_status is None
    assert events[0].to_status == "DRAFT_QUOTE"


def test_happy_path_to_delivered_with_pin(db: Session) -> None:
    rider = _rider(db, "+233200000101")
    task = _assigned(db, rider)
    for status in (
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
        DeliveryStatus.DELIVERED,
    ):
        transition(
            db, task, status, actor_type=ActorType.RIDER, actor_rider_id=rider.id, now=NOW
        )
        db.commit()
    assert task.status == "DELIVERED"
    assert task.proof_type == "PIN"
    assert task.delivered_at is not None
    assert task.version == 7
    assert [event.to_status for event in _events(db, task)] == [
        "DRAFT_QUOTE",
        "SEARCHING",
        "ASSIGNED",
        "ARRIVING_PICKUP",
        "PICKED_UP",
        "EN_ROUTE",
        "ARRIVING_DROPOFF",
        "DELIVERED",
    ]


def test_invalid_transition_rejected(db: Session) -> None:
    task = _task(db)
    with pytest.raises(InvalidTransition):
        transition(db, task, DeliveryStatus.DELIVERED, actor_type=ActorType.RIDER, now=NOW)
    db.rollback()
    assert task.status == "DRAFT_QUOTE"


def test_wrong_actor_rejected(db: Session) -> None:
    task = _task(db)
    with pytest.raises(InvalidTransition):
        transition(db, task, DeliveryStatus.SEARCHING, actor_type=ActorType.RIDER, now=NOW)
    db.rollback()


def test_terminal_state_has_no_outgoing_transitions(db: Session) -> None:
    task = _searching(db)
    transition(
        db, task, DeliveryStatus.EXPIRED_NO_RIDER, actor_type=ActorType.SYSTEM, now=NOW
    )
    db.commit()
    with pytest.raises(InvalidTransition):
        transition(db, task, DeliveryStatus.SEARCHING, actor_type=ActorType.SENDER, now=NOW)
    db.rollback()


def test_sender_cannot_cancel_after_pickup(db: Session) -> None:
    rider = _rider(db, "+233200000102")
    task = _assigned(db, rider)
    for status in (DeliveryStatus.ARRIVING_PICKUP, DeliveryStatus.PICKED_UP):
        transition(
            db, task, status, actor_type=ActorType.RIDER, actor_rider_id=rider.id, now=NOW
        )
    db.commit()
    with pytest.raises(InvalidTransition):
        transition(
            db,
            task,
            DeliveryStatus.CANCELLED_BY_SENDER,
            actor_type=ActorType.SENDER,
            now=NOW,
        )
    db.rollback()


def test_rider_cancel_returns_to_searching_and_clears_assignment(db: Session) -> None:
    rider = _rider(db, "+233200000103")
    task = _assigned(db, rider)
    transition(
        db,
        task,
        DeliveryStatus.SEARCHING,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        reason="Motorcycle breakdown",
        now=NOW,
    )
    db.commit()
    assert task.status == "SEARCHING"
    assert task.assigned_rider_id is None
    assert task.searching_started_at is not None


def test_package_invalid_rider_cancel_is_terminal_and_needs_reason(db: Session) -> None:
    rider = _rider(db, "+233200000104")
    task = _assigned(db, rider)
    with pytest.raises(GuardViolation):
        transition(
            db,
            task,
            DeliveryStatus.CANCELLED_BY_RIDER,
            actor_type=ActorType.RIDER,
            actor_rider_id=rider.id,
            now=NOW,
        )
    db.rollback()
    transition(
        db,
        task,
        DeliveryStatus.CANCELLED_BY_RIDER,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        reason="Prohibited item: alcohol",
        now=NOW,
    )
    db.commit()
    assert task.status == "CANCELLED_BY_RIDER"
    assert task.cancelled_at is not None


def test_system_cancel_requires_reason(db: Session) -> None:
    task = _searching(db)
    with pytest.raises(GuardViolation):
        transition(
            db,
            task,
            DeliveryStatus.CANCELLED_BY_SYSTEM,
            actor_type=ActorType.ADMIN,
            now=NOW,
        )
    db.rollback()


def test_unable_to_deliver_return_flow(db: Session) -> None:
    rider = _rider(db, "+233200000105")
    task = _assigned(db, rider)
    for status in (
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
    ):
        transition(
            db, task, status, actor_type=ActorType.RIDER, actor_rider_id=rider.id, now=NOW
        )
    transition(
        db,
        task,
        DeliveryStatus.UNABLE_TO_DELIVER,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        reason="Recipient unreachable after 5 minute wait",
        now=NOW,
    )
    transition(db, task, DeliveryStatus.RETURNING, actor_type=ActorType.SENDER, now=NOW)
    transition(
        db,
        task,
        DeliveryStatus.RETURNED,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        now=NOW,
    )
    db.commit()
    assert task.status == "RETURNED"
    assert task.proof_type == "RETURN_CODE"
    assert task.returned_at is not None


def test_deliver_without_pin_requires_reason_and_photo(db: Session) -> None:
    rider = _rider(db, "+233200000106")
    task = _assigned(db, rider)
    for status in (
        DeliveryStatus.ARRIVING_PICKUP,
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
    ):
        transition(
            db, task, status, actor_type=ActorType.RIDER, actor_rider_id=rider.id, now=NOW
        )
    db.commit()
    with pytest.raises(GuardViolation):
        transition(
            db,
            task,
            DeliveryStatus.DELIVERED,
            actor_type=ActorType.RIDER,
            actor_rider_id=rider.id,
            proof_type="WITHOUT_PIN",
            now=NOW,
        )
    db.rollback()
    transition(
        db,
        task,
        DeliveryStatus.DELIVERED,
        actor_type=ActorType.RIDER,
        actor_rider_id=rider.id,
        proof_type="WITHOUT_PIN",
        proof_photo_key="proof/task-1.jpg",
        reason="Recipient present, PIN lost",
        now=NOW,
    )
    db.commit()
    assert task.proof_type == "WITHOUT_PIN"
    assert task.proof_photo_key == "proof/task-1.jpg"


def test_only_assigned_rider_may_act(db: Session) -> None:
    rider = _rider(db, "+233200000107")
    other = _rider(db, "+233200000108")
    task = _assigned(db, rider)
    with pytest.raises(GuardViolation):
        transition(
            db,
            task,
            DeliveryStatus.ARRIVING_PICKUP,
            actor_type=ActorType.RIDER,
            actor_rider_id=other.id,
            now=NOW,
        )
    db.rollback()


def test_assign_requires_rider(db: Session) -> None:
    task = _searching(db)
    with pytest.raises(GuardViolation):
        transition(db, task, DeliveryStatus.ASSIGNED, actor_type=ActorType.RIDER, now=NOW)
    db.rollback()


def test_idempotent_replay_returns_recorded_result(db: Session) -> None:
    task = _task(db)
    transition(
        db,
        task,
        DeliveryStatus.SEARCHING,
        actor_type=ActorType.SENDER,
        idempotency_key="confirm-1",
        now=NOW,
    )
    db.commit()
    version = task.version
    transition(
        db,
        task,
        DeliveryStatus.SEARCHING,
        actor_type=ActorType.SENDER,
        idempotency_key="confirm-1",
        now=NOW,
    )
    db.commit()
    assert task.version == version
    assert len(_events(db, task)) == 2


def test_idempotency_key_reuse_for_other_transition_conflicts(db: Session) -> None:
    task = _task(db)
    transition(
        db,
        task,
        DeliveryStatus.SEARCHING,
        actor_type=ActorType.SENDER,
        idempotency_key="confirm-1",
        now=NOW,
    )
    db.commit()
    with pytest.raises(IdempotencyConflict):
        transition(
            db,
            task,
            DeliveryStatus.CANCELLED_BY_SENDER,
            actor_type=ActorType.SENDER,
            idempotency_key="confirm-1",
            now=NOW,
        )
    db.rollback()


def test_stale_version_conflicts(db: Session) -> None:
    task = _searching(db)
    stale = DeliveryTask(
        id=task.id, source_type="COURIER", status="SEARCHING", version=task.version - 1
    )
    with pytest.raises(TransitionConflict):
        transition(
            db,
            stale,
            DeliveryStatus.CANCELLED_BY_SENDER,
            actor_type=ActorType.SENDER,
            now=NOW,
        )
    db.rollback()


def test_one_active_delivery_per_rider(db: Session) -> None:
    rider = _rider(db, "+233200000109")
    _assigned(db, rider)
    second = _searching(db)
    with pytest.raises(IntegrityError):
        transition(
            db,
            second,
            DeliveryStatus.ASSIGNED,
            actor_type=ActorType.RIDER,
            actor_rider_id=rider.id,
            assigned_rider_id=rider.id,
            now=NOW,
        )
        db.commit()
    db.rollback()
