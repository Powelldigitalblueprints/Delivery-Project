"""Transition service for delivery tasks (design §2).

Every transition is a guarded compare-and-swap on ``(id, status, version)``
and appends a ``delivery_events`` row in the same transaction. Callers own
the transaction: this module flushes but never commits, matching how the
existing endpoints commit after their service work.

Out of scope here, by design slice: dispatch offers/acceptance rules,
pickup-code and PIN verification, timeouts/workers, fees and payments.
Those slices call ``transition`` with their own guards satisfied; this core
only enforces the state graph, actor rules, reason/proof discipline,
idempotency and the one-active-delivery-per-rider invariant.
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.state_machine import (
    ALLOWED_TRANSITIONS,
    REASON_REQUIRED,
    TERMINAL_STATUSES,
    ActorType,
    DeliveryStatus,
)


class DeliveryError(Exception):
    """Base error with a stable machine code for the API layer (design §6)."""

    code = "DELIVERY_ERROR"


class InvalidTransition(DeliveryError):
    code = "INVALID_TRANSITION"


class TransitionConflict(DeliveryError):
    """The task changed underneath the caller (stale status/version)."""

    code = "TRANSITION_CONFLICT"


class IdempotencyConflict(DeliveryError):
    """An idempotency key was reused for a different transition."""

    code = "IDEMPOTENCY_CONFLICT"


class GuardViolation(DeliveryError):
    code = "GUARD_VIOLATION"


def create_delivery_task(
    db: Session,
    *,
    source_type: str,
    source_id: UUID | None = None,
    pickup_address_text: str | None = None,
    pickup_latitude: Decimal | None = None,
    pickup_longitude: Decimal | None = None,
    dropoff_address_text: str | None = None,
    dropoff_latitude: Decimal | None = None,
    dropoff_longitude: Decimal | None = None,
    actor_type: ActorType = ActorType.SYSTEM,
    actor_user_id: UUID | None = None,
    now: datetime | None = None,
) -> DeliveryTask:
    """Create a task in DRAFT_QUOTE with its creation event."""
    if source_type not in ("COURIER", "MARKETPLACE"):
        raise GuardViolation(f"Unknown source_type: {source_type}")
    task = DeliveryTask(
        id=uuid4(),
        source_type=source_type,
        source_id=source_id,
        status=DeliveryStatus.DRAFT_QUOTE.value,
        version=0,
        pickup_address_text=pickup_address_text,
        pickup_latitude=pickup_latitude,
        pickup_longitude=pickup_longitude,
        dropoff_address_text=dropoff_address_text,
        dropoff_latitude=dropoff_latitude,
        dropoff_longitude=dropoff_longitude,
        created_at=now or datetime.now(UTC),
        updated_at=now or datetime.now(UTC),
    )
    db.add(task)
    db.flush()
    db.add(
        DeliveryEvent(
            id=uuid4(),
            seq=0,
            task_id=task.id,
            actor_type=actor_type.value,
            actor_user_id=actor_user_id,
            from_status=None,
            to_status=DeliveryStatus.DRAFT_QUOTE.value,
            created_at=now or datetime.now(UTC),
        )
    )
    db.flush()
    return task


def _find_idempotent_event(
    db: Session, task_id: UUID, idempotency_key: str
) -> DeliveryEvent | None:
    return db.scalar(
        select(DeliveryEvent).where(
            DeliveryEvent.task_id == task_id,
            DeliveryEvent.idempotency_key == idempotency_key,
        )
    )


def transition(
    db: Session,
    task: DeliveryTask,
    to_status: DeliveryStatus,
    *,
    actor_type: ActorType,
    actor_user_id: UUID | None = None,
    actor_rider_id: UUID | None = None,
    assigned_rider_id: UUID | None = None,
    reason: str | None = None,
    proof_type: str | None = None,
    proof_photo_key: str | None = None,
    idempotency_key: str | None = None,
    metadata: dict | None = None,
    now: datetime | None = None,
) -> DeliveryTask:
    """Move ``task`` to ``to_status`` if the state graph and guards allow it.

    ``assigned_rider_id`` is required for SEARCHING -> ASSIGNED (the dispatch
    slice decides *which* rider; this core only records the claim and lets
    the partial unique index reject a second active task for that rider).
    A rider cancelling back to SEARCHING clears the assignment.
    """
    now = now or datetime.now(UTC)

    if idempotency_key is not None:
        existing = _find_idempotent_event(db, task.id, idempotency_key)
        if existing is not None:
            if existing.to_status == to_status.value and existing.actor_type == actor_type.value:
                db.refresh(task)
                return task
            raise IdempotencyConflict(
                f"Idempotency key already used for {existing.to_status} "
                f"by {existing.actor_type}"
            )

    from_status = DeliveryStatus(task.status)
    allowed_actors = ALLOWED_TRANSITIONS.get((from_status, to_status))
    if allowed_actors is None:
        raise InvalidTransition(f"{from_status.value} -> {to_status.value} is not allowed")
    if actor_type not in allowed_actors:
        raise InvalidTransition(
            f"{actor_type.value} cannot trigger {from_status.value} -> {to_status.value}"
        )
    if to_status in REASON_REQUIRED and not (reason and reason.strip()):
        raise GuardViolation(f"A reason is required for {to_status.value}")

    # Only the assigned rider may act on an assigned task.
    if (
        actor_type is ActorType.RIDER
        and task.assigned_rider_id is not None
        and actor_rider_id is not None
        and actor_rider_id != task.assigned_rider_id
    ):
        raise GuardViolation("Only the assigned rider may perform this transition")

    values: dict = {
        "status": to_status.value,
        "version": DeliveryTask.version + 1,
        "updated_at": now,
    }

    if to_status is DeliveryStatus.SEARCHING and from_status is DeliveryStatus.DRAFT_QUOTE:
        values["searching_started_at"] = now
    elif to_status is DeliveryStatus.ASSIGNED:
        if assigned_rider_id is None:
            raise GuardViolation("assigned_rider_id is required to assign a task")
        values["assigned_rider_id"] = assigned_rider_id
        values["assigned_at"] = now
    elif to_status is DeliveryStatus.SEARCHING:
        # Rider pre-pickup cancel: release the rider for reassignment. The
        # original searching_started_at is preserved (design §3).
        values["assigned_rider_id"] = None
        values["assigned_at"] = None
    elif to_status is DeliveryStatus.PICKED_UP:
        values["picked_up_at"] = now
    elif to_status is DeliveryStatus.DELIVERED:
        proof = proof_type or "PIN"
        if proof == "WITHOUT_PIN" and not (reason and reason.strip() and proof_photo_key):
            raise GuardViolation(
                "Delivering without PIN requires a reason and a proof photo"
            )
        if proof not in ("PIN", "WITHOUT_PIN"):
            raise GuardViolation(f"Invalid proof_type for delivery: {proof}")
        values["proof_type"] = proof
        values["proof_photo_key"] = proof_photo_key
        values["delivered_at"] = now
    elif to_status is DeliveryStatus.RETURNED:
        values["proof_type"] = proof_type or "RETURN_CODE"
        values["proof_photo_key"] = proof_photo_key
        values["returned_at"] = now
    elif to_status in TERMINAL_STATUSES:
        values["cancelled_at"] = now

    result = db.execute(
        update(DeliveryTask)
        .where(
            DeliveryTask.id == task.id,
            DeliveryTask.status == from_status.value,
            DeliveryTask.version == task.version,
        )
        .values(**values)
    )
    if result.rowcount != 1:
        raise TransitionConflict(
            f"Task {task.id} changed concurrently; reload and retry"
        )

    db.add(
        DeliveryEvent(
            id=uuid4(),
            seq=task.version + 1,
            task_id=task.id,
            actor_type=actor_type.value,
            actor_user_id=actor_user_id,
            from_status=from_status.value,
            to_status=to_status.value,
            reason=reason,
            idempotency_key=idempotency_key,
            event_metadata=metadata,
            created_at=now,
        )
    )
    db.flush()
    db.refresh(task)
    return task
