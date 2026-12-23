"""Protected administrator review endpoints for riders and merchants.

Access is permission-based: ``riders.review`` / ``merchants.review`` (seeded
on the ``admin`` role by migration 0007). Every decision records the actor on
the entity (``reviewed_by``/``reviewed_at``) and appends an
``admin_review_events`` audit row in the same transaction. Slice 8:
rider suspension runs through admin ops so its dispatch/custody
effects (offer cancel/cascade, pre-pickup release, custody handover
flag, offline) always happen — there is no effect-free suspend path.
"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.models import AdminReviewEvent
from app.modules.admin.ops import OpsError
from app.modules.admin.ops import suspend_rider as suspend_rider_with_effects
from app.modules.admin.schemas import (
    AdminMerchantResponse,
    AdminRiderResponse,
    ReviewDecisionRequest,
)
from app.modules.dispatch.service import DispatchConfig
from app.modules.identity.dependencies import (
    PERMISSION_MERCHANTS_REVIEW,
    PERMISSION_RIDERS_REVIEW,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.merchants.models import Merchant
from app.modules.riders.models import RiderProfile

router = APIRouter(prefix="/admin", tags=["admin"])

_REVIEWABLE = {"PENDING", "UNDER_REVIEW"}
# action -> (allowed from-statuses, resulting status)
_TRANSITIONS = {
    "APPROVE": (_REVIEWABLE | {"SUSPENDED"}, "APPROVED"),
    "REJECT": (_REVIEWABLE, "REJECTED"),
    "SUSPEND": ({"APPROVED"}, "SUSPENDED"),
}
_STATUSES = {"PENDING", "UNDER_REVIEW", "APPROVED", "REJECTED", "SUSPENDED"}


def _apply_decision(
    db: Session,
    *,
    actor: User,
    entity_type: str,
    entity: RiderProfile | Merchant,
    action: str,
    reason: str | None,
) -> None:
    allowed_from, to_status = _TRANSITIONS[action]
    if entity.status not in allowed_from:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot {action.lower()} an application in status {entity.status}",
        )
    if action == "REJECT" and not reason:
        raise HTTPException(status_code=422, detail="A rejection reason is required")

    from_status = entity.status
    entity.status = to_status
    entity.rejection_reason = reason if action == "REJECT" else None
    entity.reviewed_at = datetime.now(UTC)
    entity.reviewed_by = actor.id
    db.add(
        AdminReviewEvent(
            id=uuid4(),
            actor_user_id=actor.id,
            entity_type=entity_type,
            entity_id=entity.id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
        )
    )
    db.commit()
    db.refresh(entity)


def _get_rider(db: Session, rider_id: UUID) -> RiderProfile:
    rider = db.get(RiderProfile, rider_id)
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider application not found")
    return rider


def _get_merchant(db: Session, merchant_id: UUID) -> Merchant:
    merchant = db.get(Merchant, merchant_id)
    if merchant is None:
        raise HTTPException(status_code=404, detail="Merchant application not found")
    return merchant


def _status_filter(status_filter: str | None) -> str | None:
    if status_filter is None:
        return None
    value = status_filter.strip().upper()
    if value not in _STATUSES:
        raise HTTPException(status_code=422, detail="Unsupported status filter")
    return value


@router.get("/riders", response_model=list[AdminRiderResponse])
def list_riders(
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    _actor: User = Depends(require_permission(PERMISSION_RIDERS_REVIEW)),
    db: Session = Depends(get_db),
) -> list[AdminRiderResponse]:
    query = select(RiderProfile).order_by(RiderProfile.created_at.asc())
    value = _status_filter(status_filter)
    if value is not None:
        query = query.where(RiderProfile.status == value)
    return [AdminRiderResponse.model_validate(r) for r in db.scalars(query).all()]


@router.post("/riders/{rider_id}/approve", response_model=AdminRiderResponse)
def approve_rider(
    rider_id: UUID,
    payload: ReviewDecisionRequest | None = None,
    actor: User = Depends(require_permission(PERMISSION_RIDERS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminRiderResponse:
    rider = _get_rider(db, rider_id)
    _apply_decision(
        db,
        actor=actor,
        entity_type="RIDER",
        entity=rider,
        action="APPROVE",
        reason=payload.reason if payload else None,
    )
    return AdminRiderResponse.model_validate(rider)


@router.post("/riders/{rider_id}/reject", response_model=AdminRiderResponse)
def reject_rider(
    rider_id: UUID,
    payload: ReviewDecisionRequest,
    actor: User = Depends(require_permission(PERMISSION_RIDERS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminRiderResponse:
    rider = _get_rider(db, rider_id)
    _apply_decision(
        db,
        actor=actor,
        entity_type="RIDER",
        entity=rider,
        action="REJECT",
        reason=payload.reason,
    )
    return AdminRiderResponse.model_validate(rider)


@router.post("/riders/{rider_id}/suspend", response_model=AdminRiderResponse)
def suspend_rider(
    rider_id: UUID,
    payload: ReviewDecisionRequest | None = None,
    actor: User = Depends(require_permission(PERMISSION_RIDERS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminRiderResponse:
    rider = _get_rider(db, rider_id)
    if rider.status != "APPROVED":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot suspend an application in status {rider.status}",
        )
    settings = get_settings()
    try:
        effects = suspend_rider_with_effects(
            db,
            actor=actor,
            rider=rider,
            reason=payload.reason if payload else "",
            dispatch_config=DispatchConfig.from_settings(settings),
            sms_encryption_key=settings.notification_encryption_key,
        )
    except OpsError as error:
        db.rollback()
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "detail": str(error)},
        ) from error
    db.commit()
    db.refresh(rider)
    response = AdminRiderResponse.model_validate(rider)
    response.suspension_effects = effects.details
    return response


@router.get("/merchants", response_model=list[AdminMerchantResponse])
def list_merchants(
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    _actor: User = Depends(require_permission(PERMISSION_MERCHANTS_REVIEW)),
    db: Session = Depends(get_db),
) -> list[AdminMerchantResponse]:
    query = select(Merchant).order_by(Merchant.created_at.asc())
    value = _status_filter(status_filter)
    if value is not None:
        query = query.where(Merchant.status == value)
    return [AdminMerchantResponse.model_validate(m) for m in db.scalars(query).all()]


@router.post("/merchants/{merchant_id}/approve", response_model=AdminMerchantResponse)
def approve_merchant(
    merchant_id: UUID,
    payload: ReviewDecisionRequest | None = None,
    actor: User = Depends(require_permission(PERMISSION_MERCHANTS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminMerchantResponse:
    merchant = _get_merchant(db, merchant_id)
    _apply_decision(
        db,
        actor=actor,
        entity_type="MERCHANT",
        entity=merchant,
        action="APPROVE",
        reason=payload.reason if payload else None,
    )
    return AdminMerchantResponse.model_validate(merchant)


@router.post("/merchants/{merchant_id}/reject", response_model=AdminMerchantResponse)
def reject_merchant(
    merchant_id: UUID,
    payload: ReviewDecisionRequest,
    actor: User = Depends(require_permission(PERMISSION_MERCHANTS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminMerchantResponse:
    merchant = _get_merchant(db, merchant_id)
    _apply_decision(
        db,
        actor=actor,
        entity_type="MERCHANT",
        entity=merchant,
        action="REJECT",
        reason=payload.reason,
    )
    return AdminMerchantResponse.model_validate(merchant)


@router.post("/merchants/{merchant_id}/suspend", response_model=AdminMerchantResponse)
def suspend_merchant(
    merchant_id: UUID,
    payload: ReviewDecisionRequest | None = None,
    actor: User = Depends(require_permission(PERMISSION_MERCHANTS_REVIEW)),
    db: Session = Depends(get_db),
) -> AdminMerchantResponse:
    merchant = _get_merchant(db, merchant_id)
    _apply_decision(
        db,
        actor=actor,
        entity_type="MERCHANT",
        entity=merchant,
        action="SUSPEND",
        reason=payload.reason if payload else None,
    )
    return AdminMerchantResponse.model_validate(merchant)
