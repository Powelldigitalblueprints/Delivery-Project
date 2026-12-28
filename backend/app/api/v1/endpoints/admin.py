"""Protected administrator endpoints: rider/merchant review, customers, reports.

Access is permission-based: ``riders.review`` / ``merchants.review`` (seeded
on the ``admin`` role by migration 0007) for review decisions, and
``deliveries.ops`` for the read-only customer list and report summary.
Every decision records the actor on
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
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.models import AdminReviewEvent
from app.modules.admin.ops import OpsError
from app.modules.admin.ops import suspend_rider as suspend_rider_with_effects
from app.modules.admin.schemas import (
    AdminCustomerResponse,
    AdminMerchantResponse,
    AdminReportSummary,
    AdminRiderResponse,
    ReviewDecisionRequest,
)
from app.modules.claims.models import Claim
from app.modules.courier.models import CourierOrder
from app.modules.customers.models import CustomerProfile
from app.modules.dispatch.service import DispatchConfig
from app.modules.identity.dependencies import (
    PERMISSION_DELIVERIES_OPS,
    PERMISSION_MERCHANTS_REVIEW,
    PERMISSION_RIDERS_REVIEW,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.merchants.models import Merchant
from app.modules.money.models import CodCollection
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


def _like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/customers", response_model=list[AdminCustomerResponse])
def list_customers(
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    _actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> list[AdminCustomerResponse]:
    """Registered users with courier-order aggregates, most recent first.

    Users with no orders are included (zero counts, null last order) so
    new sign-ups are visible; ``q`` matches phone, email or profile name.
    """
    order_count = func.count(CourierOrder.id)
    delivered_count = func.coalesce(
        func.sum(case((CourierOrder.status == "DELIVERED", 1), else_=0)), 0
    )
    last_order_at = func.max(CourierOrder.created_at)
    query = (
        select(
            User,
            CustomerProfile.first_name,
            CustomerProfile.last_name,
            order_count.label("order_count"),
            delivered_count.label("delivered_count"),
            last_order_at.label("last_order_at"),
        )
        .outerjoin(CustomerProfile, CustomerProfile.user_id == User.id)
        .outerjoin(CourierOrder, CourierOrder.customer_user_id == User.id)
        .group_by(User.id, CustomerProfile.first_name, CustomerProfile.last_name)
        .order_by(last_order_at.desc().nullslast(), User.created_at.desc())
        .limit(limit)
    )
    term = (q or "").strip()
    if term:
        pattern = _like_pattern(term)
        query = query.where(
            or_(
                User.phone_e164.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                CustomerProfile.first_name.ilike(pattern, escape="\\"),
                CustomerProfile.last_name.ilike(pattern, escape="\\"),
            )
        )
    return [
        AdminCustomerResponse(
            id=user.id,
            phone_e164=user.phone_e164,
            email=user.email,
            first_name=first_name,
            last_name=last_name,
            status=user.status,
            created_at=user.created_at,
            order_count=int(orders),
            delivered_count=int(delivered),
            last_order_at=last_order,
        )
        for user, first_name, last_name, orders, delivered, last_order in db.execute(
            query
        ).all()
    ]


def _count_by(db: Session, column) -> dict[str, int]:
    rows = db.execute(
        select(column, func.count()).group_by(column).order_by(column)
    ).all()
    return {str(key): int(count) for key, count in rows}


def _sum(db: Session, column, *where) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(column), 0)).where(*where)) or 0)


@router.get("/reports/summary", response_model=AdminReportSummary)
def report_summary(
    _actor: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
    db: Session = Depends(get_db),
) -> AdminReportSummary:
    """All-time aggregates from live rows only; nothing is estimated."""
    orders_by_status = _count_by(db, CourierOrder.status)
    cod_collected_goods = _sum(db, CodCollection.collected_goods_pesewas)
    cod_remitted = _sum(db, CodCollection.remitted_pesewas)
    return AdminReportSummary(
        generated_at=datetime.now(UTC),
        orders_total=sum(orders_by_status.values()),
        orders_by_status=orders_by_status,
        orders_by_payment_state=_count_by(db, CourierOrder.payment_state),
        delivered_count=orders_by_status.get("DELIVERED", 0),
        delivery_fees_total_pesewas=_sum(db, CourierOrder.delivery_fee_pesewas),
        delivery_fees_delivered_pesewas=_sum(
            db,
            CourierOrder.delivery_fee_pesewas,
            CourierOrder.status == "DELIVERED",
        ),
        cod_collected_goods_pesewas=cod_collected_goods,
        cod_collected_total_pesewas=_sum(db, CodCollection.collected_total_pesewas),
        cod_remitted_pesewas=cod_remitted,
        cod_outstanding_pesewas=cod_collected_goods - cod_remitted,
        merchants_by_status=_count_by(db, Merchant.status),
        riders_by_status=_count_by(db, RiderProfile.status),
        customers_count=int(db.scalar(select(func.count(User.id))) or 0),
        claims_by_status=_count_by(db, Claim.status),
    )
