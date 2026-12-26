"""Admin ops endpoints (design §2/§3/§6, slice 8).

Code unlock, force transitions/reassign, without-PIN queue and the
contact-reveal audit view. Each endpoint names exactly one permission
(slice-1 pattern, seeded by migration 0014, no implicit shortcut) and
every call — reads included — writes an ``admin_audit_events`` row.
Rider suspension with effects stays on the slice-1 route
(``POST /admin/riders/{id}/suspend``, ``riders.review``) so there is
no second, effect-free way to suspend.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.audit import record_admin_audit
from app.modules.admin.board import (
    admin_board,
    admin_task_detail,
    dispatch_monitor,
    list_admin_tasks,
)
from app.modules.admin.models import AdminAuditEvent, AdminReviewEvent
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
    AdminBoardResponse,
    AdminDeliveryResponse,
    AdminTaskDetailResponse,
    AdminTaskListResponse,
    AuditLogEntry,
    AuditLogResponse,
    ContactRevealResponse,
    DispatchMonitorResponse,
    DocumentAccessResponse,
    ForceReassignRequest,
    ForceTransitionRequest,
    LockedCodeItem,
    PricingConfigResponse,
    UnlockCodeRequest,
    UnlockCodeResponse,
    WithoutPinDispositionRequest,
    WithoutPinItemResponse,
)
from app.modules.courier.models import CourierOrder
from app.modules.courier.pricing import PricingConfig
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.state_machine import DeliveryStatus
from app.modules.dispatch.service import DispatchConfig
from app.modules.identity.dependencies import (
    PERMISSION_DELIVERIES_AUDIT,
    PERMISSION_DELIVERIES_OPS,
    PERMISSION_RIDERS_REVIEW,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig
from app.modules.riders.models import RiderDocument
from app.modules.storage import StorageError, get_storage_provider


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value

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


# --- F4-gap reads: board / tasks / dispatch / pricing / audit ---------
# Permission-gated like every admin endpoint; each view is audited.


@router.get("/board", response_model=AdminBoardResponse)
def board(
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminBoardResponse:
    settings = get_settings()
    payload = admin_board(
        db, money_config=MoneyConfig.from_settings(settings)
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="ADMIN_BOARD_VIEWED",
        entity_type="DELIVERY_TASK",
        metadata={
            "riders": len(payload["riders"]),
            "tasks": len(payload["tasks"]),
            "offers": len(payload["offers"]),
        },
    )
    db.commit()
    return AdminBoardResponse(**payload)


@router.get("/tasks", response_model=AdminTaskListResponse)
def tasks(
    status_filter: str | None = Query(default=None, alias="status"),
    rider_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminTaskListResponse:
    rows, total = list_admin_tasks(
        db, status=status_filter, rider_id=rider_id,
        limit=limit, offset=offset,
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="ADMIN_TASKS_VIEWED",
        entity_type="DELIVERY_TASK",
        metadata={"status": status_filter, "count": len(rows), "total": total},
    )
    db.commit()
    return AdminTaskListResponse(
        total=total, limit=limit, offset=offset, tasks=rows
    )


@router.get("/tasks/{task_id}", response_model=AdminTaskDetailResponse)
def task_detail(
    task_id: UUID,
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminTaskDetailResponse:
    detail = admin_task_detail(db, task_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "detail": "Delivery task not found"},
        )
    record_admin_audit(
        db, actor_user_id=actor.id, action="ADMIN_TASK_VIEWED",
        entity_type="DELIVERY_TASK", entity_id=task_id,
        metadata={"reference": detail["reference"]},
    )
    db.commit()
    return AdminTaskDetailResponse(**detail)


@router.get("/dispatch-monitor", response_model=DispatchMonitorResponse)
def dispatch_monitor_view(
    limit: int = Query(default=100, ge=1, le=500),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> DispatchMonitorResponse:
    payload = dispatch_monitor(
        db, limit=limit, config=DispatchConfig.from_settings(get_settings())
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="DISPATCH_MONITOR_VIEWED",
        entity_type="DISPATCH_OFFER",
        metadata={"offers": len(payload["offers"])},
    )
    db.commit()
    return DispatchMonitorResponse(**payload)


@router.get("/pricing-config", response_model=PricingConfigResponse)
def pricing_config(
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> PricingConfigResponse:
    """Settled D1-D10 config, read-only; secrets are never included."""
    settings = get_settings()
    pricing = PricingConfig.from_settings(settings)
    money = MoneyConfig.from_settings(settings)
    record_admin_audit(
        db, actor_user_id=actor.id, action="PRICING_CONFIG_VIEWED",
        entity_type="PRICING_CONFIG",
        metadata={"pricing_version": pricing.version},
    )
    db.commit()
    return PricingConfigResponse(
        pricing_version=pricing.version,
        base_fare_pesewas=pricing.base_fare_pesewas,
        per_km_pesewas=pricing.per_km_pesewas,
        minimum_fare_pesewas=pricing.minimum_fare_pesewas,
        cancel_fee_en_route_pesewas=pricing.cancel_fee_en_route_pesewas,
        wait_free_minutes=pricing.wait_free_minutes,
        wait_per_minute_pesewas=pricing.wait_per_minute_pesewas,
        wait_cap_pesewas=pricing.wait_cap_pesewas,
        rider_share_percent=pricing.rider_share_percent,
        rider_minimum_pesewas=pricing.rider_minimum_pesewas,
        road_factor=pricing.road_factor,
        quote_ttl_seconds=pricing.quote_ttl_seconds,
        surge_enabled=pricing.surge_enabled,
        surge_multiplier=pricing.surge_multiplier,
        surge_max_multiplier=pricing.surge_max_multiplier,
        dispatch_offer_expiry_seconds=settings.dispatch_offer_expiry_seconds,
        dispatch_ring_radii_m=settings.dispatch_ring_radii_m,
        dispatch_search_timeout_seconds=settings.dispatch_search_timeout_seconds,
        dispatch_location_freshness_seconds=(
            settings.dispatch_location_freshness_seconds
        ),
        liability_max_declared_pesewas=money.liability_max_declared_pesewas,
        liability_included_cover_pesewas=money.liability_included_cover_pesewas,
        liability_protection_rate_bps=money.liability_protection_rate_bps,
        liability_protection_min_pesewas=money.liability_protection_min_pesewas,
        liability_protected_max_declared_pesewas=(
            money.liability_protected_max_declared_pesewas
        ),
        claim_window_business_days=money.claim_window_business_days,
        claims_reserve_per_order_pesewas=money.claims_reserve_per_order_pesewas,
        cod_cash_max_per_order_pesewas=money.cod_cash_max_per_order_pesewas,
        cod_rider_cash_cap_pesewas=money.cod_rider_cash_cap_pesewas,
        cod_remit_deadline_time=money.cod_remit_deadline_time,
        cod_remit_after_cap_hours=money.cod_remit_after_cap_hours,
        cod_fee_pesewas=money.cod_fee_pesewas,
        cod_fee_rider_share_pesewas=money.cod_fee_rider_share_pesewas,
        cod_momo_max_per_order_pesewas=money.cod_momo_max_per_order_pesewas,
        cod_probation_deliveries=money.cod_probation_deliveries,
        cod_probation_days=money.cod_probation_days,
        cod_probation_max_per_order_pesewas=(
            money.cod_probation_max_per_order_pesewas
        ),
        cod_probation_cash_cap_pesewas=money.cod_probation_cash_cap_pesewas,
    )


@router.get("/audit-log", response_model=AuditLogResponse)
def audit_log(
    action: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    actor: User = Depends(require_permission(PERMISSION_DELIVERIES_AUDIT)),
    db: Session = Depends(get_db),
) -> AuditLogResponse:
    """Unified audit read (admin audit + review events), newest first.

    Viewing the log is itself audited — that row appears on the
    next read, exactly like contact-reveals.
    """
    audit_query = select(AdminAuditEvent)
    review_query = select(AdminReviewEvent)
    if action:
        audit_query = audit_query.where(AdminAuditEvent.action == action)
        review_query = review_query.where(AdminReviewEvent.action == action)
    if entity_type:
        audit_query = audit_query.where(
            AdminAuditEvent.entity_type == entity_type
        )
        review_query = review_query.where(
            AdminReviewEvent.entity_type == entity_type
        )
    entries: list[AuditLogEntry] = [
        AuditLogEntry(
            id=event.id,
            source="ADMIN_AUDIT",
            actor_user_id=event.actor_user_id,
            action=event.action,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            reason=event.reason,
            metadata=event.event_metadata,
            created_at=_aware(event.created_at),
        )
        for event in db.scalars(audit_query).all()
    ] + [
        AuditLogEntry(
            id=event.id,
            source="ADMIN_REVIEW",
            actor_user_id=event.actor_user_id,
            action=event.action,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            reason=event.reason,
            metadata={
                "from_status": event.from_status,
                "to_status": event.to_status,
            },
            created_at=_aware(event.created_at),
        )
        for event in db.scalars(review_query).all()
    ]
    entries.sort(key=lambda e: e.created_at, reverse=True)
    total = len(entries)
    page = entries[offset : offset + limit]
    record_admin_audit(
        db, actor_user_id=actor.id, action="AUDIT_LOG_VIEWED",
        entity_type="ADMIN_AUDIT_EVENT",
        metadata={
            "action_filter": action,
            "entity_type_filter": entity_type,
            "count": len(page),
            "total": total,
        },
    )
    db.commit()
    return AuditLogResponse(
        total=total, limit=limit, offset=offset, entries=page
    )


@router.post(
    "/riders/{rider_id}/documents/{document_id}/access-url",
    response_model=DocumentAccessResponse,
)
def document_access_url(
    rider_id: UUID,
    document_id: UUID,
    actor: User = Depends(require_permission(PERMISSION_RIDERS_REVIEW)),
    db: Session = Depends(get_db),
) -> DocumentAccessResponse:
    """Short-lived private document URL; 501 until storage exists."""
    document = db.scalar(
        select(RiderDocument).where(
            RiderDocument.id == document_id,
            RiderDocument.rider_id == rider_id,
        )
    )
    if document is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "detail": "Document not found"},
        )
    record_admin_audit(
        db, actor_user_id=actor.id, action="RIDER_DOCUMENT_ACCESS_REQUESTED",
        entity_type="RIDER_DOCUMENT", entity_id=document.id,
        metadata={"rider_id": str(rider_id), "type": document.document_type},
    )
    db.commit()
    provider = get_storage_provider(get_settings())
    try:
        presigned = provider.presign_download(storage_key=document.storage_key)
    except StorageError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "detail": str(error)},
        ) from error
    return DocumentAccessResponse(
        document_id=document.id,
        url=presigned.download_url,
        expires_at=presigned.expires_at,
    )
