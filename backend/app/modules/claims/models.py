"""Damage/loss claims (design §5 liability, §8 slice 8).

One claim per courier order, filed by the sender. Caps, the claim
window and the reserve levy are decision D4 values (settled
2026-12-23, recommended package) from ``MoneyConfig``
(env-overridable); the
claim row snapshots the declared value, protection selection, cover
cap and delivery fee it was assessed under so a later config change
never rewrites a filed claim. Money is integer pesewas.

Approval posts to the slice-7 ledger (draw on ``platform:claims_reserve``,
shortfall to platform expense, credit the claimant payable); payment
settles that payable. Both postings are idempotent per claim, so a
claim can never be paid twice. ``claim_events`` is the append-only
state history.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base
from app.modules.deliveries.models import JSONVariant

CLAIM_TYPES = ("DAMAGE", "LOSS")
CLAIM_STATUSES = ("SUBMITTED", "UNDER_REVIEW", "APPROVED", "REJECTED", "PAID")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (
        CheckConstraint(
            f"claim_type IN ({_in_list(CLAIM_TYPES)})",
            name="ck_claims_claim_type",
        ),
        CheckConstraint(
            f"status IN ({_in_list(CLAIM_STATUSES)})",
            name="ck_claims_status",
        ),
        CheckConstraint(
            "claimed_amount_pesewas > 0 AND declared_value_pesewas >= 0 "
            "AND cover_cap_pesewas >= 0 AND delivery_fee_pesewas >= 0 "
            "AND protection_fee_pesewas >= 0",
            name="ck_claims_amounts",
        ),
        CheckConstraint(
            "(approved_goods_pesewas IS NULL OR approved_goods_pesewas >= 0) "
            "AND (approved_fee_refund_pesewas IS NULL "
            "OR approved_fee_refund_pesewas >= 0) "
            "AND (approved_total_pesewas IS NULL OR approved_total_pesewas > 0) "
            "AND reserve_draw_pesewas >= 0 AND platform_shortfall_pesewas >= 0",
            name="ck_claims_approved_amounts",
        ),
        # One claim per order (slice-8 rule; a rejected claim is final
        # in v1 — reopening is a later, deliberate feature).
        Index("uq_claims_one_per_order", "order_id", unique=True),
        Index(
            "uq_claims_claimant_idempotency_key",
            "claimant_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_claims_status_created", "status", "created_at"),
        Index("ix_claims_claimant_created", "claimant_user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # The sender is the claimant (design §5); recipients have no account
    # relationship to the order in v1.
    claimant_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    claim_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="SUBMITTED"
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # Proven loss/damage value asserted by the claimant; approval is
    # capped at min(claimed, cover cap) — declared value binds both ways.
    claimed_amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    # Snapshots assessed under (decision D4 (settled 2026-12-23) config at filing time).
    declared_value_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    protection_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    protection_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    cover_cap_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_fee_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    # Photo evidence references are required to file; proof of value is
    # the brief's second leg and is recorded when supplied.
    evidence_photo_keys: Mapped[list] = mapped_column(JSONVariant, nullable=False)
    proof_of_value_key: Mapped[str | None] = mapped_column(String(512))
    # Window anchor: delivery/return timestamp the 3-business-day
    # window (decision D4 (settled 2026-12-23)) was measured from, plus its deadline.
    window_anchor_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    claim_deadline_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(120))

    reviewed_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    review_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_goods_pesewas: Mapped[int | None] = mapped_column(Integer)
    approved_fee_refund_pesewas: Mapped[int | None] = mapped_column(Integer)
    approved_total_pesewas: Mapped[int | None] = mapped_column(Integer)
    # How the approval was funded: reserve draw + platform shortfall
    # always sum to the approved total.
    reserve_draw_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    platform_shortfall_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_ledger_transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="SET NULL")
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Payment is recorded against an external reference (manual MoMo in
    # v1; no live provider call is made by this slice).
    payout_method: Mapped[str | None] = mapped_column(String(20))
    payout_reference: Mapped[str | None] = mapped_column(String(160))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payout_ledger_transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("ledger_transactions.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
        onupdate=func.now(),
    )


class ClaimEvent(Base):
    """Append-only claim state history (actor, from, to, reason)."""

    __tablename__ = "claim_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('SENDER', 'ADMIN', 'SYSTEM')",
            name="ck_claim_events_actor_type",
        ),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN ({_in_list(CLAIM_STATUSES)})",
            name="ck_claim_events_from_status",
        ),
        CheckConstraint(
            f"to_status IN ({_in_list(CLAIM_STATUSES)})",
            name="ck_claim_events_to_status",
        ),
        Index("uq_claim_events_claim_seq", "claim_id", "seq", unique=True),
        Index("ix_claim_events_claim_created", "claim_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # Per-claim sequence so same-timestamp events order correctly.
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("claims.id", ondelete="CASCADE"), nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    event_metadata: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


CLAIMS_TABLES = (Claim.__table__, ClaimEvent.__table__)
