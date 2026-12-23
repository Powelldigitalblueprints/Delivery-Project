"""Claims service (design §5 liability, §8 slice 8).

Decision D4 settled 2026-12-23 (recommended package): caps, window
and reserve values come from ``MoneyConfig`` (env-overridable).
Rules implemented:

- The sender claims, once per order, for DAMAGE or LOSS, with photo
  evidence references, within the claim window (default 3 business
  days) measured from the delivery/return timestamp. Ghana public
  holidays are not modelled in v1 — business days are Mon-Fri (UTC,
  which is Accra local time).
- Goods cover cap = min(declared, included cover), or min(declared,
  protected maximum) when declared-value protection was bought.
  Approval pays min(claimed, cap) goods plus the delivery-fee refund
  (admin may approve less, never more than the caps).
- Approval posts the reserve-accounting hook into the slice-7 ledger:
  debit ``platform:claims_reserve`` up to its balance, debit
  ``platform:expense:claims`` for the shortfall, credit the claimant
  payable. Payment settles the payable against provider clearing with
  an external reference recorded (manual MoMo in v1, no provider call).
- Every posting and state change is idempotent per claim: replaying
  approve/pay returns the recorded claim and posts nothing again, so
  a claim can never be double-paid. Rejection requires a reason.

Callers own the transaction: flush, never commit.
"""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.admin.audit import record_admin_audit
from app.modules.claims.models import Claim, ClaimEvent
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig
from app.modules.money.service import (
    PLATFORM_CLAIMS_RESERVE,
    PROVIDER_CLEARING,
    account_balance,
    post_ledger,
)

PLATFORM_CLAIMS_EXPENSE = "platform:expense:claims"


def claimant_payable_account(user_id: UUID) -> str:
    return f"customer:{user_id}:claims_payable"


class ClaimError(Exception):
    code = "CLAIM_ERROR"
    status_code = 422


class ClaimNotFound(ClaimError):
    code = "CLAIM_NOT_FOUND"
    status_code = 404


class OrderNotClaimable(ClaimError):
    code = "ORDER_NOT_CLAIMABLE"
    status_code = 409


class ClaimWindowExpired(ClaimError):
    code = "CLAIM_WINDOW_EXPIRED"
    status_code = 422


class ClaimAlreadyExists(ClaimError):
    code = "CLAIM_ALREADY_EXISTS"
    status_code = 409


class EvidenceRequired(ClaimError):
    code = "EVIDENCE_REQUIRED"
    status_code = 422


class InvalidClaimTransition(ClaimError):
    code = "INVALID_CLAIM_TRANSITION"
    status_code = 409


class ClaimAmountExceedsCap(ClaimError):
    code = "CLAIM_AMOUNT_EXCEEDS_CAP"
    status_code = 422


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def add_business_days(start: date, days: int) -> date:
    """``start`` plus ``days`` Mon-Fri business days (start excluded)."""
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def claim_deadline(anchor: datetime, *, business_days: int) -> datetime:
    """End of day (UTC = Accra) ``business_days`` after the anchor date."""
    deadline_date = add_business_days(_aware(anchor).date(), business_days)
    return datetime.combine(deadline_date, time(23, 59, 59), tzinfo=UTC)


def _event(
    db: Session,
    claim: Claim,
    *,
    actor_type: str,
    actor_user_id: UUID | None,
    from_status: str | None,
    to_status: str,
    reason: str | None = None,
    metadata: dict | None = None,
    now: datetime,
) -> None:
    seq = db.scalar(
        select(func.coalesce(func.max(ClaimEvent.seq), -1)).where(
            ClaimEvent.claim_id == claim.id
        )
    )
    db.add(
        ClaimEvent(
            id=uuid4(),
            seq=int(seq) + 1,
            claim_id=claim.id,
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            event_metadata=metadata,
            created_at=now,
        )
    )
    db.flush()


def submit_claim(
    db: Session,
    *,
    sender: User,
    order_id: UUID,
    claim_type: str,
    description: str,
    claimed_amount_pesewas: int,
    evidence_photo_keys: list[str],
    proof_of_value_key: str | None = None,
    idempotency_key: str | None = None,
    config: MoneyConfig,
    now: datetime | None = None,
) -> Claim:
    """File the sender's one claim for a delivered/returned order."""
    now = now or datetime.now(UTC)
    if idempotency_key is not None:
        existing = db.scalar(
            select(Claim).where(
                Claim.claimant_user_id == sender.id,
                Claim.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.order_id != order_id:
                raise ClaimAlreadyExists(
                    "Idempotency key already used for a different order's claim"
                )
            return existing

    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id,
            CourierOrder.customer_user_id == sender.id,
        )
    )
    if order is None:
        raise ClaimNotFound("Order not found")
    if db.scalar(select(Claim.id).where(Claim.order_id == order.id)) is not None:
        raise ClaimAlreadyExists("A claim already exists for this order")
    if claim_type not in ("DAMAGE", "LOSS"):
        raise ClaimError(f"Unknown claim_type: {claim_type}")
    if claimed_amount_pesewas <= 0:
        raise ClaimError("Claimed amount must be positive")
    evidence = [key.strip() for key in evidence_photo_keys if key and key.strip()]
    if not evidence:
        raise EvidenceRequired(
            "Photo evidence references are required to file a claim"
        )

    task = db.get(DeliveryTask, order.delivery_task_id)
    anchor = None
    if task is not None and task.status == "DELIVERED":
        anchor = _aware(task.delivered_at)
    elif task is not None and task.status == "RETURNED":
        anchor = _aware(task.returned_at)
    if task is None or anchor is None:
        raise OrderNotClaimable(
            "Claims open once the delivery is delivered or returned; "
            f"this order is {task.status if task else 'unknown'}"
        )
    deadline = claim_deadline(anchor, business_days=config.claim_window_business_days)
    if now > deadline:
        raise ClaimWindowExpired(
            f"Claim window closed at {deadline.isoformat()} "
            f"({config.claim_window_business_days} business days after "
            "delivery/return, decision D4 (settled 2026-12-23))"
        )

    quote = db.get(CourierQuote, order.quote_id)
    declared = quote.declared_value_pesewas if quote else 0
    claim = Claim(
        id=uuid4(),
        order_id=order.id,
        task_id=task.id,
        claimant_user_id=sender.id,
        claim_type=claim_type,
        status="SUBMITTED",
        description=description.strip(),
        claimed_amount_pesewas=claimed_amount_pesewas,
        declared_value_pesewas=declared,
        protection_selected=order.protection_selected,
        protection_fee_pesewas=order.protection_fee_pesewas,
        cover_cap_pesewas=config.cover_cap_for(
            declared_value_pesewas=declared,
            protection_selected=order.protection_selected,
        ),
        delivery_fee_pesewas=order.delivery_fee_pesewas,
        evidence_photo_keys=evidence,
        proof_of_value_key=proof_of_value_key,
        window_anchor_at=anchor,
        claim_deadline_at=deadline,
        submitted_at=now,
        idempotency_key=idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(claim)
    db.flush()
    _event(
        db,
        claim,
        actor_type="SENDER",
        actor_user_id=sender.id,
        from_status=None,
        to_status="SUBMITTED",
        metadata={
            "claim_type": claim_type,
            "claimed_amount_pesewas": claimed_amount_pesewas,
            "cover_cap_pesewas": claim.cover_cap_pesewas,
            "protection_selected": claim.protection_selected,
        },
        now=now,
    )
    return claim


def get_claim(db: Session, claim_id: UUID) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise ClaimNotFound("Claim not found")
    return claim


def list_claims(
    db: Session, *, status: str | None = None, limit: int = 100
) -> list[Claim]:
    query = select(Claim).order_by(Claim.created_at.asc()).limit(limit)
    if status is not None:
        query = query.where(Claim.status == status)
    return list(db.scalars(query).all())


def start_review(
    db: Session, *, claim: Claim, actor: User, now: datetime | None = None
) -> Claim:
    """SUBMITTED -> UNDER_REVIEW; replaying is a no-op."""
    now = now or datetime.now(UTC)
    if claim.status == "UNDER_REVIEW":
        return claim
    if claim.status != "SUBMITTED":
        raise InvalidClaimTransition(
            f"A {claim.status} claim cannot move to UNDER_REVIEW"
        )
    claim.status = "UNDER_REVIEW"
    claim.reviewed_by_user_id = actor.id
    claim.review_started_at = now
    claim.updated_at = now
    db.flush()
    _event(
        db, claim, actor_type="ADMIN", actor_user_id=actor.id,
        from_status="SUBMITTED", to_status="UNDER_REVIEW", now=now,
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIM_REVIEW_STARTED",
        entity_type="CLAIM", entity_id=claim.id, now=now,
    )
    return claim


def approve_claim(
    db: Session,
    *,
    claim: Claim,
    actor: User,
    approved_goods_pesewas: int | None = None,
    approved_fee_refund_pesewas: int | None = None,
    reason: str | None = None,
    config: MoneyConfig,
    now: datetime | None = None,
) -> Claim:
    """Approve and post the reserve hook exactly once (replay-safe).

    Defaults pay the full entitlement: goods min(claimed, cover cap)
    plus the whole delivery-fee refund (brief D4 recommended remedy).
    The protection fee itself is a premium and is not refunded.
    """
    now = now or datetime.now(UTC)
    if claim.status in ("APPROVED", "PAID"):
        return claim  # replay: recorded approval stands, nothing re-posts
    if claim.status not in ("SUBMITTED", "UNDER_REVIEW"):
        raise InvalidClaimTransition(f"A {claim.status} claim cannot be approved")

    goods_cap = min(claim.claimed_amount_pesewas, claim.cover_cap_pesewas)
    goods = goods_cap if approved_goods_pesewas is None else approved_goods_pesewas
    fee_refund = (
        claim.delivery_fee_pesewas
        if approved_fee_refund_pesewas is None
        else approved_fee_refund_pesewas
    )
    if goods < 0 or goods > goods_cap:
        raise ClaimAmountExceedsCap(
            f"Approved goods amount must be between 0 and {goods_cap} pesewas "
            "(min of claimed amount and cover cap)"
        )
    if fee_refund < 0 or fee_refund > claim.delivery_fee_pesewas:
        raise ClaimAmountExceedsCap(
            "Approved fee refund must be between 0 and the delivery fee "
            f"({claim.delivery_fee_pesewas} pesewas)"
        )
    total = goods + fee_refund
    if total <= 0:
        raise ClaimError("Approved total must be positive; reject instead")

    # Draw on the claims reserve first; the platform bears the shortfall.
    reserve_balance = -account_balance(db, PLATFORM_CLAIMS_RESERVE)
    reserve_draw = min(max(reserve_balance, 0), total)
    shortfall = total - reserve_draw
    transaction, _replayed = post_ledger(
        db,
        kind="CLAIM_APPROVAL",
        idempotency_key=f"claim-approval:{claim.id}",
        entries=[
            (PLATFORM_CLAIMS_RESERVE, reserve_draw, 0),
            (PLATFORM_CLAIMS_EXPENSE, shortfall, 0),
            (claimant_payable_account(claim.claimant_user_id), 0, total),
        ],
        order_id=claim.order_id,
        task_id=claim.task_id,
        memo=f"Claim {claim.id} approved ({claim.claim_type})",
        metadata={
            "claim_id": str(claim.id),
            "goods_pesewas": goods,
            "fee_refund_pesewas": fee_refund,
            "reserve_draw_pesewas": reserve_draw,
            "platform_shortfall_pesewas": shortfall,
        },
        now=now,
    )

    from_status = claim.status
    claim.status = "APPROVED"
    claim.reviewed_by_user_id = actor.id
    claim.approved_goods_pesewas = goods
    claim.approved_fee_refund_pesewas = fee_refund
    claim.approved_total_pesewas = total
    claim.reserve_draw_pesewas = reserve_draw
    claim.platform_shortfall_pesewas = shortfall
    claim.approved_at = now
    claim.approval_ledger_transaction_id = transaction.id
    claim.updated_at = now
    db.flush()
    _event(
        db, claim, actor_type="ADMIN", actor_user_id=actor.id,
        from_status=from_status, to_status="APPROVED", reason=reason,
        metadata={
            "approved_total_pesewas": total,
            "reserve_draw_pesewas": reserve_draw,
            "platform_shortfall_pesewas": shortfall,
        },
        now=now,
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIM_APPROVED",
        entity_type="CLAIM", entity_id=claim.id, reason=reason,
        metadata={"approved_total_pesewas": total}, now=now,
    )
    return claim


def reject_claim(
    db: Session,
    *,
    claim: Claim,
    actor: User,
    reason: str,
    now: datetime | None = None,
) -> Claim:
    """Reject with a mandatory reason; replaying is a no-op."""
    now = now or datetime.now(UTC)
    if claim.status == "REJECTED":
        return claim
    if claim.status not in ("SUBMITTED", "UNDER_REVIEW"):
        raise InvalidClaimTransition(f"A {claim.status} claim cannot be rejected")
    if not reason or not reason.strip():
        raise ClaimError("A rejection reason is required")
    from_status = claim.status
    claim.status = "REJECTED"
    claim.reviewed_by_user_id = actor.id
    claim.rejection_reason = reason.strip()
    claim.rejected_at = now
    claim.updated_at = now
    db.flush()
    _event(
        db, claim, actor_type="ADMIN", actor_user_id=actor.id,
        from_status=from_status, to_status="REJECTED",
        reason=claim.rejection_reason, now=now,
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIM_REJECTED",
        entity_type="CLAIM", entity_id=claim.id,
        reason=claim.rejection_reason, now=now,
    )
    return claim


def pay_claim(
    db: Session,
    *,
    claim: Claim,
    actor: User,
    payout_reference: str,
    payout_method: str = "MOMO",
    now: datetime | None = None,
) -> Claim:
    """Settle an approved claim exactly once (replay-safe).

    Records the external payment reference and posts payable ->
    provider clearing; no live provider call is made in this slice.
    """
    now = now or datetime.now(UTC)
    if claim.status == "PAID":
        return claim  # replay: never double-pay
    if claim.status != "APPROVED":
        raise InvalidClaimTransition(
            f"Only an APPROVED claim can be paid; this claim is {claim.status}"
        )
    if not payout_reference or not payout_reference.strip():
        raise ClaimError("A payout reference is required")
    total = claim.approved_total_pesewas or 0
    transaction, _replayed = post_ledger(
        db,
        kind="CLAIM_PAYOUT",
        idempotency_key=f"claim-payout:{claim.id}",
        entries=[
            (claimant_payable_account(claim.claimant_user_id), total, 0),
            (PROVIDER_CLEARING, 0, total),
        ],
        order_id=claim.order_id,
        task_id=claim.task_id,
        memo=f"Claim {claim.id} paid via {payout_method}",
        metadata={
            "claim_id": str(claim.id),
            "payout_method": payout_method,
            "payout_reference": payout_reference.strip(),
        },
        now=now,
    )
    claim.status = "PAID"
    claim.payout_method = payout_method
    claim.payout_reference = payout_reference.strip()
    claim.paid_at = now
    claim.payout_ledger_transaction_id = transaction.id
    claim.updated_at = now
    db.flush()
    _event(
        db, claim, actor_type="ADMIN", actor_user_id=actor.id,
        from_status="APPROVED", to_status="PAID",
        metadata={
            "payout_method": payout_method,
            "payout_reference": claim.payout_reference,
            "amount_pesewas": total,
        },
        now=now,
    )
    record_admin_audit(
        db, actor_user_id=actor.id, action="CLAIM_PAID",
        entity_type="CLAIM", entity_id=claim.id,
        metadata={"amount_pesewas": total}, now=now,
    )
    return claim
