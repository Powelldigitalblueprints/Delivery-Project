"""Claims endpoints (design §5/§6, slice 8).

Sender: file and read the one claim on their own order.
Admin: queue/detail behind ``claims.review``, pay behind
``claims.pay`` (slice-1 permission pattern, no implicit shortcut).
Every admin read and decision is audit-logged.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.admin.audit import record_admin_audit
from app.modules.claims.models import Claim
from app.modules.claims.schemas import (
    ClaimApprove,
    ClaimCreate,
    ClaimPay,
    ClaimReject,
    ClaimResponse,
)
from app.modules.claims.service import (
    ClaimError,
    approve_claim,
    get_claim,
    list_claims,
    pay_claim,
    reject_claim,
    start_review,
    submit_claim,
)
from app.modules.identity.dependencies import (
    PERMISSION_CLAIMS_PAY,
    PERMISSION_CLAIMS_REVIEW,
    get_current_user,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig

router = APIRouter(tags=["claims"])


def _config() -> MoneyConfig:
    return MoneyConfig.from_settings(get_settings())


def _raise(error: ClaimError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def _response(claim: Claim) -> ClaimResponse:
    return ClaimResponse(
        id=claim.id,
        order_id=claim.order_id,
        task_id=claim.task_id,
        claimant_user_id=claim.claimant_user_id,
        claim_type=claim.claim_type,
        status=claim.status,
        description=claim.description,
        claimed_amount_pesewas=claim.claimed_amount_pesewas,
        declared_value_pesewas=claim.declared_value_pesewas,
        protection_selected=claim.protection_selected,
        protection_fee_pesewas=claim.protection_fee_pesewas,
        cover_cap_pesewas=claim.cover_cap_pesewas,
        delivery_fee_pesewas=claim.delivery_fee_pesewas,
        evidence_photo_keys=list(claim.evidence_photo_keys or []),
        proof_of_value_key=claim.proof_of_value_key,
        window_anchor_at=claim.window_anchor_at,
        claim_deadline_at=claim.claim_deadline_at,
        submitted_at=claim.submitted_at,
        approved_goods_pesewas=claim.approved_goods_pesewas,
        approved_fee_refund_pesewas=claim.approved_fee_refund_pesewas,
        approved_total_pesewas=claim.approved_total_pesewas,
        reserve_draw_pesewas=claim.reserve_draw_pesewas,
        platform_shortfall_pesewas=claim.platform_shortfall_pesewas,
        approved_at=claim.approved_at,
        rejection_reason=claim.rejection_reason,
        rejected_at=claim.rejected_at,
        payout_method=claim.payout_method,
        payout_reference=claim.payout_reference,
        paid_at=claim.paid_at,
        created_at=claim.created_at,
        updated_at=claim.updated_at,
    )


# --- Sender ------------------------------------------------------------


@router.post(
    "/courier/orders/{order_id}/claims",
    response_model=ClaimResponse,
    status_code=status.HTTP_201_CREATED,
)
def file_claim(
    order_id: UUID,
    payload: ClaimCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    try:
        claim = submit_claim(
            db,
            sender=current_user,
            order_id=order_id,
            claim_type=payload.claim_type,
            description=payload.description,
            claimed_amount_pesewas=payload.claimed_amount_pesewas,
            evidence_photo_keys=payload.evidence_photo_keys,
            proof_of_value_key=payload.proof_of_value_key,
            idempotency_key=idempotency_key,
            config=_config(),
        )
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(claim)
    return _response(claim)


@router.get("/courier/orders/{order_id}/claims", response_model=list[ClaimResponse])
def read_own_claim(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ClaimResponse]:
    claims = db.scalars(
        select(Claim).where(
            Claim.order_id == order_id,
            Claim.claimant_user_id == current_user.id,
        )
    ).all()
    return [_response(claim) for claim in claims]


# --- Admin -------------------------------------------------------------


@router.get("/admin/claims", response_model=list[ClaimResponse])
def claims_queue(
    status_filter: str | None = Query(default=None, alias="status"),
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_REVIEW)),
    db: Session = Depends(get_db),
) -> list[ClaimResponse]:
    value = status_filter.strip().upper() if status_filter else None
    if value is not None and value not in (
        "SUBMITTED", "UNDER_REVIEW", "APPROVED", "REJECTED", "PAID",
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_STATUS_FILTER", "detail": "Unknown status"},
        )
    claims = list_claims(db, status=value)
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIMS_QUEUE_VIEWED",
        entity_type="CLAIM", metadata={"status": value, "count": len(claims)},
    )
    db.commit()
    return [_response(claim) for claim in claims]


@router.get("/admin/claims/{claim_id}", response_model=ClaimResponse)
def claim_detail(
    claim_id: UUID,
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_REVIEW)),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    try:
        claim = get_claim(db, claim_id)
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIM_VIEWED",
        entity_type="CLAIM", entity_id=claim.id,
    )
    db.commit()
    db.refresh(claim)
    return _response(claim)


@router.post("/admin/claims/{claim_id}/start-review", response_model=ClaimResponse)
def start_claim_review(
    claim_id: UUID,
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_REVIEW)),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    try:
        claim = start_review(db, claim=get_claim(db, claim_id), actor=actor)
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(claim)
    return _response(claim)


@router.post("/admin/claims/{claim_id}/approve", response_model=ClaimResponse)
def approve(
    claim_id: UUID,
    payload: ClaimApprove | None = None,
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_REVIEW)),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    payload = payload or ClaimApprove()
    try:
        claim = approve_claim(
            db,
            claim=get_claim(db, claim_id),
            actor=actor,
            approved_goods_pesewas=payload.approved_goods_pesewas,
            approved_fee_refund_pesewas=payload.approved_fee_refund_pesewas,
            reason=payload.reason,
            config=_config(),
        )
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(claim)
    return _response(claim)


@router.post("/admin/claims/{claim_id}/reject", response_model=ClaimResponse)
def reject(
    claim_id: UUID,
    payload: ClaimReject,
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_REVIEW)),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    try:
        claim = reject_claim(
            db, claim=get_claim(db, claim_id), actor=actor, reason=payload.reason
        )
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(claim)
    return _response(claim)


@router.post("/admin/claims/{claim_id}/pay", response_model=ClaimResponse)
def pay(
    claim_id: UUID,
    payload: ClaimPay,
    actor: User = Depends(require_permission(PERMISSION_CLAIMS_PAY)),
    db: Session = Depends(get_db),
) -> ClaimResponse:
    try:
        claim = pay_claim(
            db,
            claim=get_claim(db, claim_id),
            actor=actor,
            payout_reference=payload.payout_reference,
            payout_method=payload.payout_method,
        )
    except ClaimError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(claim)
    return _response(claim)
