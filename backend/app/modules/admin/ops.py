"""Admin operations (design §2/§3/§6, slice 8).

Support powers, each permission-gated at the endpoint, reason-bearing
where it changes state, and audit-logged (``admin_audit_events`` plus a
``delivery_events`` row on the task timeline):

- Unlock a pickup code / delivery PIN after attempt-cap lockout
  (slice 5 locks; support unlocks — attempts reset, never the code).
- Force transitions through the state-machine guardrails: only the
  ``ADMIN_FORCEABLE_TRANSITIONS`` edges exist; proof-bearing edges
  (PICKED_UP, DELIVERED, RETURNED) and terminal exits are rejected,
  never silently jumped. Force-cancel/expiry cancel live offers, void
  open intents and refund prepaid escrow; no sender cancel fee is
  charged for a platform-side cancellation.
- Force-reassign (support-led handover, design §3): same-status rider
  swap with custody note once the parcel is picked up; the prior
  rider's authority ends because every job endpoint is assigned-rider
  only.
- Without-PIN review queue + recorded disposition.
- Contact-reveal audit view (who saw which phone fields, when; the
  numbers themselves are never stored on reveal rows).
- Rider suspension effects: no new offers (eligibility already
  requires APPROVED), live offer cancelled and cascaded, pre-pickup
  assignment released back to SEARCHING and cascaded, parcel-in-custody
  assignment kept and flagged HANDOVER_REQUIRED for force-reassign
  (auto-unassigning a carried parcel would orphan custody), rider set
  offline. A suspended rider carrying a parcel may still complete that
  one delivery with PIN proof; they can take no new work.

Callers own the transaction: flush, never commit.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.admin.audit import record_admin_audit
from app.modules.admin.models import AdminReviewEvent, WithoutPinReview
from app.modules.courier.models import CourierOrder
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import DeliveryError, transition
from app.modules.deliveries.state_machine import (
    ACTIVE_ASSIGNMENT_STATUSES,
    ADMIN_FORCEABLE_TRANSITIONS,
    TERMINAL_STATUSES,
    ActorType,
    DeliveryStatus,
)
from app.modules.dispatch.models import DispatchOffer, RiderAvailability
from app.modules.dispatch.service import DispatchConfig, ensure_offer
from app.modules.identity.models import User
from app.modules.jobs.models import ContactReveal
from app.modules.money.config import MoneyConfig
from app.modules.money.service import auto_refund_escrow_remainder, void_open_intents
from app.modules.riders.models import RiderProfile

_CODE_FIELDS = {
    "PICKUP_CODE": ("pickup_code_attempts", "pickup_code_locked_at"),
    "DELIVERY_PIN": ("delivery_pin_attempts", "delivery_pin_locked_at"),
}


class OpsError(Exception):
    code = "OPS_ERROR"
    status_code = 422


class OpsNotFound(OpsError):
    code = "NOT_FOUND"
    status_code = 404


class CodeNotLocked(OpsError):
    code = "CODE_NOT_LOCKED"
    status_code = 409


class IllegalForceTransition(OpsError):
    code = "INVALID_TRANSITION"
    status_code = 409


class RiderNotAssignable(OpsError):
    code = "RIDER_NOT_ASSIGNABLE"
    status_code = 409


class AlreadyDispositioned(OpsError):
    code = "ALREADY_DISPOSITIONED"
    status_code = 409


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def _require_reason(reason: str | None) -> str:
    if not reason or len(reason.strip()) < 3:
        raise OpsError("A reason of at least 3 characters is required")
    return reason.strip()


def _order_for_task(db: Session, task: DeliveryTask) -> CourierOrder | None:
    if task.source_type != "COURIER" or task.source_id is None:
        return None
    return db.get(CourierOrder, task.source_id)


def _mirror_order(db: Session, task: DeliveryTask, now: datetime) -> None:
    order = _order_for_task(db, task)
    if order is not None:
        order.status = task.status
        order.updated_at = now
        db.flush()


def _record_task_event(
    db: Session,
    task: DeliveryTask,
    *,
    actor: User,
    reason: str,
    metadata: dict,
    now: datetime,
    values: dict | None = None,
) -> None:
    """Same-status admin action on the timeline (unlock, reassign, ...).

    Bumps the task version by compare-and-swap so the event sequence
    stays unique and ordered against real transitions.
    """
    update_values = {"version": DeliveryTask.version + 1, "updated_at": now}
    if values:
        update_values.update(values)
    result = db.execute(
        update(DeliveryTask)
        .where(
            DeliveryTask.id == task.id,
            DeliveryTask.status == task.status,
            DeliveryTask.version == task.version,
        )
        .values(**update_values)
    )
    if result.rowcount != 1:
        raise OpsError(f"Task {task.id} changed concurrently; reload and retry")
    db.add(
        DeliveryEvent(
            id=uuid4(),
            seq=task.version + 1,
            task_id=task.id,
            actor_type=ActorType.ADMIN.value,
            actor_user_id=actor.id,
            from_status=task.status,
            to_status=task.status,
            reason=reason,
            event_metadata=metadata,
            created_at=now,
        )
    )
    db.flush()
    db.refresh(task)


def _cancel_live_offers(db: Session, task: DeliveryTask, now: datetime) -> int:
    result = db.execute(
        update(DispatchOffer)
        .where(DispatchOffer.task_id == task.id, DispatchOffer.status == "OFFERED")
        .values(status="CANCELLED", responded_at=now, updated_at=now)
    )
    db.flush()
    return result.rowcount or 0


# --- Code unlock -------------------------------------------------------


@dataclass
class UnlockResult:
    order: CourierOrder
    code_type: str
    previous_attempts: int
    locked_at: datetime


def list_locked_codes(db: Session, *, limit: int = 100) -> list[CourierOrder]:
    return list(
        db.scalars(
            select(CourierOrder)
            .where(
                (CourierOrder.pickup_code_locked_at.is_not(None))
                | (CourierOrder.delivery_pin_locked_at.is_not(None))
            )
            .order_by(CourierOrder.updated_at.asc())
            .limit(limit)
        ).all()
    )


def unlock_code(
    db: Session,
    *,
    actor: User,
    order_id: UUID,
    code_type: str,
    reason: str,
    now: datetime | None = None,
) -> UnlockResult:
    """Reset attempts and clear the lock; the code itself never changes."""
    now = now or datetime.now(UTC)
    reason = _require_reason(reason)
    if code_type not in _CODE_FIELDS:
        raise OpsError(f"Unknown code_type: {code_type}")
    order = db.get(CourierOrder, order_id)
    if order is None:
        raise OpsNotFound("Order not found")
    attempts_attr, locked_attr = _CODE_FIELDS[code_type]
    locked_at = _aware(getattr(order, locked_attr))
    if locked_at is None:
        raise CodeNotLocked(f"{code_type} is not locked for this order")
    previous_attempts = getattr(order, attempts_attr)
    setattr(order, attempts_attr, 0)
    setattr(order, locked_attr, None)
    order.updated_at = now
    db.flush()
    task = db.get(DeliveryTask, order.delivery_task_id)
    if task is not None:
        _record_task_event(
            db,
            task,
            actor=actor,
            reason=reason,
            metadata={
                "admin_action": "CODE_UNLOCK",
                "code_type": code_type,
                "previous_attempts": previous_attempts,
                "locked_at": locked_at.isoformat(),
            },
            now=now,
        )
    record_admin_audit(
        db,
        actor_user_id=actor.id,
        action="CODE_UNLOCKED",
        entity_type="COURIER_ORDER",
        entity_id=order.id,
        reason=reason,
        metadata={"code_type": code_type, "previous_attempts": previous_attempts},
        now=now,
    )
    return UnlockResult(order, code_type, previous_attempts, locked_at)


# --- Force transitions / reassign --------------------------------------


def _check_assignable(db: Session, rider: RiderProfile, task: DeliveryTask) -> None:
    if rider.status != "APPROVED":
        raise RiderNotAssignable(
            f"Rider is {rider.status}; only APPROVED riders can be assigned"
        )
    active = db.scalar(
        select(DeliveryTask.id).where(
            DeliveryTask.assigned_rider_id == rider.id,
            DeliveryTask.id != task.id,
            DeliveryTask.status.in_(
                [status.value for status in ACTIVE_ASSIGNMENT_STATUSES]
            ),
        )
    )
    if active is not None:
        raise RiderNotAssignable("Rider already holds an active delivery")


def force_transition(
    db: Session,
    *,
    actor: User,
    task_id: UUID,
    to_status: DeliveryStatus,
    reason: str,
    rider_id: UUID | None = None,
    idempotency_key: str | None = None,
    dispatch_config: DispatchConfig,
    money_config: MoneyConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> DeliveryTask:
    """Drive one guardrailed admin edge; illegal jumps are rejected."""
    now = now or datetime.now(UTC)
    reason = _require_reason(reason)
    task = db.get(DeliveryTask, task_id)
    if task is None:
        raise OpsNotFound("Delivery task not found")

    if idempotency_key is not None:
        existing = db.scalar(
            select(DeliveryEvent).where(
                DeliveryEvent.task_id == task.id,
                DeliveryEvent.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.to_status != to_status.value:
                raise IllegalForceTransition(
                    f"Idempotency key already used for {existing.to_status}"
                )
            db.refresh(task)
            return task  # replay: no duplicate transition or audit row

    from_status = DeliveryStatus(task.status)
    if (from_status, to_status) not in ADMIN_FORCEABLE_TRANSITIONS:
        raise IllegalForceTransition(
            f"Admin cannot force {from_status.value} -> {to_status.value}; "
            "proof-bearing and terminal-exit transitions are never forced"
        )

    order = _order_for_task(db, task)
    assigned_rider_id = None
    if to_status is DeliveryStatus.ASSIGNED:
        if rider_id is None:
            raise OpsError("rider_id is required to force-assign a task")
        rider = db.get(RiderProfile, rider_id)
        if rider is None:
            raise OpsNotFound("Rider not found")
        _check_assignable(db, rider, task)
        assigned_rider_id = rider.id
    if (
        to_status is DeliveryStatus.SEARCHING
        and from_status is DeliveryStatus.DRAFT_QUOTE
        and order is not None
        and order.payment_method == "MOMO_PREPAID"
        and order.payment_state != "PAID"
    ):
        raise IllegalForceTransition(
            "Prepaid order has not been captured; it cannot enter SEARCHING"
        )

    if to_status is not DeliveryStatus.SEARCHING or from_status in (
        DeliveryStatus.ASSIGNED,
        DeliveryStatus.ARRIVING_PICKUP,
    ):
        # A live offer must not survive leaving SEARCHING, assignment,
        # or a terminal force; unassigning re-offers via cascade below.
        _cancel_live_offers(db, task, now)

    try:
        transition(
            db,
            task,
            to_status,
            actor_type=ActorType.ADMIN,
            actor_user_id=actor.id,
            assigned_rider_id=assigned_rider_id,
            reason=reason,
            idempotency_key=idempotency_key,
            metadata={
                "admin_action": "FORCE_TRANSITION",
                "from_status": from_status.value,
                "to_status": to_status.value,
            },
            now=now,
        )
    except DeliveryError as exc:
        error = IllegalForceTransition(str(exc))
        error.code = exc.code
        raise error from exc

    # Stage stamps the rider flow would have set.
    if to_status is DeliveryStatus.ARRIVING_PICKUP and task.arriving_pickup_at is None:
        task.arriving_pickup_at = now
    elif (
        to_status is DeliveryStatus.ARRIVING_DROPOFF
        and task.arriving_dropoff_at is None
    ):
        task.arriving_dropoff_at = now
    elif to_status is DeliveryStatus.UNABLE_TO_DELIVER:
        task.unable_at = now
    elif to_status is DeliveryStatus.RETURNING:
        task.returning_at = now
    db.flush()
    _mirror_order(db, task, now)

    if to_status in TERMINAL_STATUSES and order is not None:
        # Platform-side ending: no sender cancel fee; prepaid escrow
        # remainder goes back and unpaid intents die with the order.
        auto_refund_escrow_remainder(
            db,
            order=order,
            reason=f"Admin force-{to_status.value.lower()}: {reason}",
            idempotency_key=f"admin-force-refund:{order.id}",
            config=money_config,
            now=now,
        )
        void_open_intents(db, order=order, now=now)
        if order.cancelled_at is None:
            order.cancelled_at = now
        db.flush()

    record_admin_audit(
        db,
        actor_user_id=actor.id,
        action="DELIVERY_FORCE_TRANSITION",
        entity_type="DELIVERY_TASK",
        entity_id=task.id,
        reason=reason,
        metadata={
            "from_status": from_status.value,
            "to_status": to_status.value,
            "rider_id": str(rider_id) if rider_id else None,
        },
        now=now,
    )

    if to_status is DeliveryStatus.SEARCHING and from_status in (
        DeliveryStatus.ASSIGNED,
        DeliveryStatus.ARRIVING_PICKUP,
    ):
        # Cascade at once to the next eligible rider (the released
        # rider was already offered this task, so is not re-offered).
        ensure_offer(
            db, task, config=dispatch_config,
            sms_encryption_key=sms_encryption_key, now=now,
        )
    db.flush()
    db.refresh(task)
    return task


def force_reassign(
    db: Session,
    *,
    actor: User,
    task_id: UUID,
    rider_id: UUID,
    reason: str,
    custody_note: str | None = None,
    now: datetime | None = None,
) -> DeliveryTask:
    """Support-led handover: swap the assigned rider, status unchanged."""
    now = now or datetime.now(UTC)
    reason = _require_reason(reason)
    task = db.get(DeliveryTask, task_id)
    if task is None:
        raise OpsNotFound("Delivery task not found")
    if DeliveryStatus(task.status) not in ACTIVE_ASSIGNMENT_STATUSES:
        raise IllegalForceTransition(
            f"Only an actively assigned delivery can be reassigned; "
            f"this task is {task.status} (force-assign from SEARCHING instead)"
        )
    rider = db.get(RiderProfile, rider_id)
    if rider is None:
        raise OpsNotFound("Rider not found")
    if rider.id == task.assigned_rider_id:
        raise OpsError("Task is already assigned to this rider")
    _check_assignable(db, rider, task)
    in_custody = task.picked_up_at is not None or DeliveryStatus(task.status) in (
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.EN_ROUTE,
        DeliveryStatus.ARRIVING_DROPOFF,
        DeliveryStatus.UNABLE_TO_DELIVER,
        DeliveryStatus.RETURNING,
    )
    if in_custody and not (custody_note and len(custody_note.strip()) >= 3):
        raise OpsError(
            "A custody note is required when reassigning a picked-up parcel"
        )

    previous_rider_id = task.assigned_rider_id
    _record_task_event(
        db,
        task,
        actor=actor,
        reason=reason,
        metadata={
            "admin_action": "FORCE_REASSIGN",
            "from_rider_id": str(previous_rider_id) if previous_rider_id else None,
            "to_rider_id": str(rider.id),
            "custody_note": custody_note.strip() if custody_note else None,
            "status": task.status,
        },
        now=now,
        values={"assigned_rider_id": rider.id, "assigned_at": now},
    )
    for rider_id_to_update, idle in (
        (rider.id, None),
        (previous_rider_id, now),
    ):
        if rider_id_to_update is None:
            continue
        availability = db.get(RiderAvailability, rider_id_to_update)
        if availability is not None and availability.is_online:
            availability.idle_since = idle
            availability.updated_at = now
    db.flush()
    record_admin_audit(
        db,
        actor_user_id=actor.id,
        action="DELIVERY_FORCE_REASSIGN",
        entity_type="DELIVERY_TASK",
        entity_id=task.id,
        reason=reason,
        metadata={
            "from_rider_id": str(previous_rider_id) if previous_rider_id else None,
            "to_rider_id": str(rider.id),
            "custody_note": custody_note.strip() if custody_note else None,
        },
        now=now,
    )
    db.refresh(task)
    return task


# --- Without-PIN review queue ------------------------------------------


@dataclass
class WithoutPinItem:
    task: DeliveryTask
    order: CourierOrder | None
    reason: str | None
    review: WithoutPinReview | None


def without_pin_queue(
    db: Session, *, include_dispositioned: bool = False, limit: int = 100
) -> list[WithoutPinItem]:
    tasks = db.scalars(
        select(DeliveryTask)
        .where(DeliveryTask.proof_type == "WITHOUT_PIN")
        .order_by(DeliveryTask.delivered_at.asc(), DeliveryTask.created_at.asc())
        .limit(limit)
    ).all()
    items: list[WithoutPinItem] = []
    for task in tasks:
        review = db.scalar(
            select(WithoutPinReview).where(WithoutPinReview.task_id == task.id)
        )
        if review is not None and not include_dispositioned:
            continue
        delivered_event = db.scalar(
            select(DeliveryEvent)
            .where(
                DeliveryEvent.task_id == task.id,
                DeliveryEvent.to_status == DeliveryStatus.DELIVERED.value,
            )
            .order_by(DeliveryEvent.seq.desc())
            .limit(1)
        )
        items.append(
            WithoutPinItem(
                task=task,
                order=_order_for_task(db, task),
                reason=delivered_event.reason if delivered_event else None,
                review=review,
            )
        )
    return items


def disposition_without_pin(
    db: Session,
    *,
    actor: User,
    task_id: UUID,
    disposition: str,
    note: str,
    now: datetime | None = None,
) -> WithoutPinReview:
    now = now or datetime.now(UTC)
    note = _require_reason(note)
    if disposition not in ("ACCEPTED", "ESCALATED", "INVALID_PROOF"):
        raise OpsError(f"Unknown disposition: {disposition}")
    task = db.get(DeliveryTask, task_id)
    if task is None or task.proof_type != "WITHOUT_PIN":
        raise OpsNotFound("Without-PIN delivery not found")
    existing = db.scalar(
        select(WithoutPinReview).where(WithoutPinReview.task_id == task.id)
    )
    if existing is not None:
        raise AlreadyDispositioned(
            f"This delivery was already dispositioned {existing.disposition}"
        )
    order = _order_for_task(db, task)
    review = WithoutPinReview(
        id=uuid4(),
        task_id=task.id,
        order_id=order.id if order else None,
        disposition=disposition,
        note=note,
        reviewed_by_user_id=actor.id,
        created_at=now,
    )
    db.add(review)
    db.flush()
    _record_task_event(
        db,
        task,
        actor=actor,
        reason=note,
        metadata={
            "admin_action": "WITHOUT_PIN_DISPOSITION",
            "disposition": disposition,
        },
        now=now,
    )
    record_admin_audit(
        db,
        actor_user_id=actor.id,
        action="WITHOUT_PIN_DISPOSITION",
        entity_type="DELIVERY_TASK",
        entity_id=task.id,
        reason=note,
        metadata={"disposition": disposition},
        now=now,
    )
    return review


# --- Contact-reveal audit view -----------------------------------------


def list_contact_reveals(
    db: Session,
    *,
    task_id: UUID | None = None,
    viewer_user_id: UUID | None = None,
    limit: int = 100,
) -> list[ContactReveal]:
    query = select(ContactReveal).order_by(ContactReveal.created_at.desc())
    if task_id is not None:
        query = query.where(ContactReveal.task_id == task_id)
    if viewer_user_id is not None:
        query = query.where(ContactReveal.viewer_user_id == viewer_user_id)
    return list(db.scalars(query.limit(limit)).all())


# --- Rider suspension effects ------------------------------------------


@dataclass
class SuspensionEffects:
    rider: RiderProfile
    cancelled_offer_task_id: UUID | None = None
    cascaded_offer_rider_id: UUID | None = None
    released_task_id: UUID | None = None
    handover_required_task_id: UUID | None = None
    set_offline: bool = False
    details: dict = field(default_factory=dict)


def suspend_rider(
    db: Session,
    *,
    actor: User,
    rider: RiderProfile,
    reason: str,
    dispatch_config: DispatchConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> SuspensionEffects:
    """APPROVED -> SUSPENDED with dispatch/custody effects (design §3)."""
    now = now or datetime.now(UTC)
    if rider.status != "APPROVED":
        raise OpsError(f"Cannot suspend a rider in status {rider.status}")
    reason = _require_reason(reason)
    effects = SuspensionEffects(rider=rider)

    from_status = rider.status
    rider.status = "SUSPENDED"
    rider.rejection_reason = None
    rider.reviewed_at = now
    rider.reviewed_by = actor.id
    rider.updated_at = now
    db.add(
        AdminReviewEvent(
            id=uuid4(),
            actor_user_id=actor.id,
            entity_type="RIDER",
            entity_id=rider.id,
            action="SUSPEND",
            from_status=from_status,
            to_status="SUSPENDED",
            reason=reason,
            created_at=now,
        )
    )
    db.flush()

    availability = db.get(RiderAvailability, rider.id)
    if availability is not None and availability.is_online:
        availability.is_online = False
        availability.online_since = None
        availability.idle_since = None
        availability.updated_at = now
        effects.set_offline = True
    db.flush()

    # Live offer: cancel it and cascade the task to the next candidate.
    live_offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.rider_id == rider.id, DispatchOffer.status == "OFFERED"
        )
    )
    if live_offer is not None:
        task = db.get(DeliveryTask, live_offer.task_id)
        live_offer.status = "CANCELLED"
        live_offer.responded_at = now
        live_offer.updated_at = now
        db.flush()
        effects.cancelled_offer_task_id = live_offer.task_id
        if task is not None and task.status == DeliveryStatus.SEARCHING.value:
            next_offer = ensure_offer(
                db, task, config=dispatch_config,
                sms_encryption_key=sms_encryption_key, now=now,
            )
            if next_offer is not None:
                effects.cascaded_offer_rider_id = next_offer.rider_id

    # Active delivery: release pre-pickup, flag custody for handover.
    active_task = db.scalar(
        select(DeliveryTask).where(
            DeliveryTask.assigned_rider_id == rider.id,
            DeliveryTask.status.in_(
                [status.value for status in ACTIVE_ASSIGNMENT_STATUSES]
            ),
        )
    )
    if active_task is not None:
        if DeliveryStatus(active_task.status) in (
            DeliveryStatus.ASSIGNED,
            DeliveryStatus.ARRIVING_PICKUP,
        ):
            transition(
                db,
                active_task,
                DeliveryStatus.SEARCHING,
                actor_type=ActorType.ADMIN,
                actor_user_id=actor.id,
                reason=f"Rider suspended: {reason}",
                metadata={
                    "admin_action": "RIDER_SUSPENSION_RELEASE",
                    "suspended_rider_id": str(rider.id),
                },
                now=now,
            )
            _mirror_order(db, active_task, now)
            effects.released_task_id = active_task.id
            next_offer = ensure_offer(
                db, active_task, config=dispatch_config,
                sms_encryption_key=sms_encryption_key, now=now,
            )
            if next_offer is not None and effects.cascaded_offer_rider_id is None:
                effects.cascaded_offer_rider_id = next_offer.rider_id
        else:
            # Parcel in custody: keep the assignment (orphaning custody
            # is worse) and flag it for support-led handover.
            _record_task_event(
                db,
                active_task,
                actor=actor,
                reason=f"Rider suspended with parcel in custody: {reason}",
                metadata={
                    "admin_action": "RIDER_SUSPENSION_HANDOVER_REQUIRED",
                    "suspended_rider_id": str(rider.id),
                    "status": active_task.status,
                },
                now=now,
            )
            effects.handover_required_task_id = active_task.id

    effects.details = {
        "cancelled_offer_task_id": (
            str(effects.cancelled_offer_task_id)
            if effects.cancelled_offer_task_id
            else None
        ),
        "cascaded_offer_rider_id": (
            str(effects.cascaded_offer_rider_id)
            if effects.cascaded_offer_rider_id
            else None
        ),
        "released_task_id": (
            str(effects.released_task_id) if effects.released_task_id else None
        ),
        "handover_required_task_id": (
            str(effects.handover_required_task_id)
            if effects.handover_required_task_id
            else None
        ),
        "set_offline": effects.set_offline,
    }
    record_admin_audit(
        db,
        actor_user_id=actor.id,
        action="RIDER_SUSPENDED",
        entity_type="RIDER",
        entity_id=rider.id,
        reason=reason,
        metadata=effects.details,
        now=now,
    )
    db.flush()
    db.refresh(rider)
    return effects
