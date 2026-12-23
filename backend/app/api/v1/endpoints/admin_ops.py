"""Admin ops endpoints (design §2/§3/§6, slice 8).

Code unlock, force transitions/reassign, without-PIN queue and the
contact-reveal audit view. Each endpoint names exactly one permission
(slice-1 pattern, seeded by migration 0014, no implicit shortcut) and
every call — reads included — writes an ``admin_audit_events`` row.
Rider suspension with effects stays on the slice-1 route
(``POST /admin/riders/{id}/suspend``, ``riders.review``) so there is
no second, effect-free way to suspend.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.audit import record_admin_audit
from app.modules.admin.ops import (
    OpsError,
    disposition_without_pin,
    force_reassign,
    force_transition,
    list_contact_reveals,
    list_locked_codes,
    unlock_code,
    without_pin_queue,
)
from app.modules.admin.ops_schemas import (
    AdminDeliveryResponse,
    ContactRevealResponse,
    ForceReassignRequest,
    ForceTransitionRequest,
    LockedCodeItem,
    UnlockCodeRequest,
    UnlockCodeResponse,
    WithoutPinDispositionRequest,
    WithoutPinItemResponse,
)
from app.modules.courier.models import CourierOrder
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.state_machine import DeliveryStatus
from app.modules.dispatch.service import DispatchConfig
from app.modules.identity.dependencies import (
    PERMISSION_DELIVERIES_AUDIT,
    PERMISSION_DELIVERIES_OPS,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig

router = APIRouter(prefix="/admin/ops", tags=["admin-ops"])


def _raise(error: OpsError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def _delivery_response(db: Session, task: DeliveryTask) -> AdminDeliveryResponse:
    order = None
    if task.source_type == "COURIER" and task.source_id is not None:
        order = db.get(CourierOrder, task.source_id)
    return AdminDeliveryResponse(
        task_id=task.id,
        order_id=order.id if order else None,
        reference=order.reference if order else None,
        status=task.status,
        assigned_rider_id=task.assigned_rider_id,
        proof_type=task.proof_type,
        version=task.version,
        delivered_at=task.delivered_at,
        returned_at=task.returned_at,
    )


@router.get("/locked-codes", response_model=list[LockedCodeItem])
def locked_codes(
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> list[LockedCodeItem]:
    orders = list_locked_codes(db)
    record_admin_audit(
        db, actor_user_id=actor.id, action="LOCKED_CODES_VIEWED",
        entity_type="COURIER_ORDER", metadata={"count": len(orders)},
    )
    db.commit()
    return [
        LockedCodeItem(
            order_id=order.id,
            reference=order.reference,
            status=order.status,
            pickup_code_locked_at=order.pickup_code_locked_at,
            delivery_pin_locked_at=order.delivery_pin_locked_at,
            pickup_code_attempts=order.pickup_code_attempts,
            delivery_pin_attempts=order.delivery_pin_attempts,
        )
        for order in orders
    ]


@router.post(
    "/orders/{order_id}/unlock-code", response_model=UnlockCodeResponse
)
def unlock(
    order_id: UUID,
    payload: UnlockCodeRequest,
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> UnlockCodeResponse:
    try:
        result = unlock_code(
            db,
            actor=actor,
            order_id=order_id,
            code_type=payload.code_type,
            reason=payload.reason,
        )
    except OpsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    return UnlockCodeResponse(
        order_id=result.order.id,
        reference=result.order.reference,
        code_type=result.code_type,
        previous_attempts=result.previous_attempts,
        locked_at=result.locked_at,
    )


@router.post(
    "/deliveries/{task_id}/force-transition",
    response_model=AdminDeliveryResponse,
)
def force(
    task_id: UUID,
    payload: ForceTransitionRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminDeliveryResponse:
    try:
        to_status = DeliveryStatus(payload.to_status.strip().upper())
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_TRANSITION",
                "detail": f"Unknown status: {payload.to_status}",
            },
        ) from None
    settings = get_settings()
    try:
        task = force_transition(
            db,
            actor=actor,
            task_id=task_id,
            to_status=to_status,
            reason=payload.reason,
            rider_id=payload.rider_id,
            idempotency_key=idempotency_key,
            dispatch_config=DispatchConfig.from_settings(settings),
            money_config=MoneyConfig.from_settings(settings),
            sms_encryption_key=settings.notification_encryption_key,
        )
    except OpsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(task)
    return _delivery_response(db, task)


@router.post(
    "/deliveries/{task_id}/reassign", response_model=AdminDeliveryResponse
)
def reassign(
    task_id: UUID,
    payload: ForceReassignRequest,
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminDeliveryResponse:
    try:
        task = force_reassign(
            db,
            actor=actor,
            task_id=task_id,
            rider_id=payload.rider_id,
            reason=payload.reason,
            custody_note=payload.custody_note,
        )
    except OpsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(task)
    return _delivery_response(db, task)


@router.get("/without-pin", response_model=list[WithoutPinItemResponse])
def without_pin(
    include_dispositioned: bool = Query(default=False),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> list[WithoutPinItemResponse]:
    items = without_pin_queue(db, include_dispositioned=include_dispositioned)
    record_admin_audit(
        db, actor_user_id=actor.id, action="WITHOUT_PIN_QUEUE_VIEWED",
        entity_type="DELIVERY_TASK",
        metadata={
            "include_dispositioned": include_dispositioned,
            "count": len(items),
        },
    )
    db.commit()
    return [
        WithoutPinItemResponse(
            task_id=item.task.id,
            order_id=item.order.id if item.order else None,
            reference=item.order.reference if item.order else None,
            status=item.task.status,
            assigned_rider_id=item.task.assigned_rider_id,
            proof_photo_key=item.task.proof_photo_key,
            reason=item.reason,
            delivered_at=item.task.delivered_at,
            disposition=item.review.disposition if item.review else None,
            disposition_note=item.review.note if item.review else None,
            dispositioned_at=item.review.created_at if item.review else None,
        )
        for item in items
    ]


@router.post(
    "/without-pin/{task_id}/disposition",
    response_model=WithoutPinItemResponse,
)
def disposition(
    task_id: UUID,
    payload: WithoutPinDispositionRequest,
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> WithoutPinItemResponse:
    try:
        review = disposition_without_pin(
            db,
            actor=actor,
            task_id=task_id,
            disposition=payload.disposition,
            note=payload.note,
        )
    except OpsError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(review)
    task = db.get(DeliveryTask, review.task_id)
    order = db.get(CourierOrder, review.order_id) if review.order_id else None
    return WithoutPinItemResponse(
        task_id=task.id,
        order_id=order.id if order else None,
        reference=order.reference if order else None,
        status=task.status,
        assigned_rider_id=task.assigned_rider_id,
        proof_photo_key=task.proof_photo_key,
        reason=None,
        delivered_at=task.delivered_at,
        disposition=review.disposition,
        disposition_note=review.note,
        dispositioned_at=review.created_at,
    )


@router.get("/contact-reveals", response_model=list[ContactRevealResponse])
def contact_reveals(
    task_id: UUID | None = Query(default=None),
    viewer_user_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_AUDIT)),
    db: Session = Depends(get_db),
) -> list[ContactRevealResponse]:
    reveals = list_contact_reveals(
        db, task_id=task_id, viewer_user_id=viewer_user_id, limit=limit
    )
    # Viewing the reveal log is itself audited (who looked, at what).
    record_admin_audit(
        db, actor_user_id=actor.id, action="CONTACT_REVEALS_VIEWED",
        entity_type="CONTACT_REVEAL",
        metadata={
            "task_id": str(task_id) if task_id else None,
            "viewer_user_id": str(viewer_user_id) if viewer_user_id else None,
            "count": len(reveals),
        },
    )
    db.commit()
    return [
        ContactRevealResponse(
            id=reveal.id,
            task_id=reveal.task_id,
            order_id=reveal.order_id,
            viewer_user_id=reveal.viewer_user_id,
            viewer_role=reveal.viewer_role,
            revealed_fields=reveal.revealed_fields,
            created_at=reveal.created_at,
        )
        for reveal in reveals
    ]
