"""Money models: ledger, payment intents, COD, fees, refunds, payouts.

Slice 7 (design §5, §7). Invariants carried from the README/design:
append-only double-entry ledger (every transaction's debits equal its
credits, integer pesewas, never edited after posting — corrections are
new transactions), signed idempotent payment webhooks, and COD
expected/collected/remitted reconciled separately per order.

Ledger accounts are string keys, e.g. ``provider:momo:clearing``,
``order:{id}:escrow``, ``rider:{id}:cash`` (goods cash held),
``rider:{id}:fee_cash`` (fee cash held, netted at payout),
``rider:{id}:earnings``, ``sender:{id}:cod_payable``,
``customer:{id}:receivable``, ``platform:revenue:*``,
``platform:claims_reserve``. Balances are always derived by summing
entries; there is no mutable balance column to drift.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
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

INTENT_PURPOSES = ("PREPAID_DELIVERY_FEE", "DELIVERY_FEE", "COD_COLLECTION", "FEE")
INTENT_STATUSES = (
    "REQUIRES_PAYMENT",
    "PROCESSING",
    "CAPTURED",
    "FAILED",
    "EXPIRED",
    "CANCELLED",
)
COLLECTION_METHODS = ("CASH", "MOMO")
COLLECTION_STATUSES = (
    "RECORDED",
    "PENDING_PROVIDER",
    "PARTIALLY_REMITTED",
    "REMITTED",
    "SETTLED_DIRECT",
    "SHORTFALL",
)
FEE_KINDS = ("CANCEL", "WAIT", "RETURN", "DELIVERY")
FEE_SOURCES = ("ESCROW", "RECEIVABLE", "CASH_COLLECTION", "PROVIDER")
REFUND_STATUSES = ("RECORDED", "PROCESSED", "FAILED")
PAYOUT_STATUSES = ("RECORDED", "PROCESSING", "PAID", "FAILED")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _uuid_pk() -> Mapped[UUID]:
    return mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class LedgerTransaction(Base):
    """One balanced, append-only double-entry posting."""

    __tablename__ = "ledger_transactions"
    __table_args__ = (
        CheckConstraint("currency = 'GHS'", name="ck_ledger_transactions_currency"),
        Index("ix_ledger_transactions_order_created", "order_id", "created_at"),
        Index("ix_ledger_transactions_rider_created", "rider_id", "created_at"),
        Index("ix_ledger_transactions_kind_created", "kind", "created_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    # Unique per money movement: replaying the same movement returns the
    # recorded transaction instead of posting twice.
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    order_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("courier_orders.id", ondelete="SET NULL")
    )
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="SET NULL")
    )
    rider_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="SET NULL")
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="GHS"
    )
    memo: Mapped[str | None] = mapped_column(Text)
    transaction_metadata: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    created_at: Mapped[datetime] = _created_at()


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        # Exactly one side is positive; the service enforces that the
        # entries of a transaction balance before posting.
        CheckConstraint(
            "(debit_pesewas > 0 AND credit_pesewas = 0) OR "
            "(credit_pesewas > 0 AND debit_pesewas = 0)",
            name="ck_ledger_entries_one_side_positive",
        ),
        Index("ix_ledger_entries_account_created", "account_key", "created_at"),
        Index("ix_ledger_entries_transaction", "transaction_id"),
    )

    id: Mapped[UUID] = _uuid_pk()
    transaction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
        nullable=False,
    )
    account_key: Mapped[str] = mapped_column(String(160), nullable=False)
    debit_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    credit_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    created_at: Mapped[datetime] = _created_at()


class PaymentIntent(Base):
    """A provider payment request; capture arrives by signed webhook."""

    __tablename__ = "payment_intents"
    __table_args__ = (
        CheckConstraint(
            f"purpose IN ({_in_list(INTENT_PURPOSES)})",
            name="ck_payment_intents_purpose",
        ),
        CheckConstraint(
            f"status IN ({_in_list(INTENT_STATUSES)})",
            name="ck_payment_intents_status",
        ),
        CheckConstraint(
            "amount_pesewas > 0", name="ck_payment_intents_amount_positive"
        ),
        CheckConstraint("currency = 'GHS'", name="ck_payment_intents_currency"),
        Index("ix_payment_intents_order_created", "order_id", "created_at"),
        Index("ix_payment_intents_status_expires", "status", "expires_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    purpose: Mapped[str] = mapped_column(String(30), nullable=False)
    amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="GHS"
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(
        String(160), unique=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="REQUIRES_PAYMENT"
    )
    payer_phone_e164: Mapped[str | None] = mapped_column(String(20))
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    intent_metadata: Mapped[dict | None] = mapped_column("metadata", JSONVariant)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class PaymentWebhookEvent(Base):
    """Every provider webhook delivery, kept for replay safety/audit."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PROCESSED', 'IGNORED', 'REJECTED')",
            name="ck_payment_webhook_events_status",
        ),
        Index(
            "uq_payment_webhook_events_provider_event",
            "provider",
            "provider_event_id",
            unique=True,
        ),
        Index("ix_payment_webhook_events_intent", "payment_intent_id"),
    )

    id: Mapped[UUID] = _uuid_pk()
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    payment_intent_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payment_intents.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONVariant)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class CodCollection(Base):
    """Expected vs collected vs remitted for one COD order (README)."""

    __tablename__ = "cod_collections"
    __table_args__ = (
        CheckConstraint(
            f"method IN ({_in_list(COLLECTION_METHODS)})",
            name="ck_cod_collections_method",
        ),
        CheckConstraint(
            f"status IN ({_in_list(COLLECTION_STATUSES)})",
            name="ck_cod_collections_status",
        ),
        CheckConstraint(
            "expected_goods_pesewas >= 0 AND expected_fee_pesewas >= 0 AND "
            "expected_cod_fee_pesewas >= 0 AND expected_total_pesewas >= 0 AND "
            "collected_total_pesewas >= 0 AND collected_goods_pesewas >= 0 AND "
            "remitted_pesewas >= 0",
            name="ck_cod_collections_amounts_nonnegative",
        ),
        # Remittance can never exceed the goods cash collected: rider
        # outstanding is never silently negative.
        CheckConstraint(
            "remitted_pesewas <= collected_goods_pesewas",
            name="ck_cod_collections_remitted_within_collected",
        ),
        Index("ix_cod_collections_rider_status", "rider_id", "status"),
        Index("ix_cod_collections_status_due", "status", "remit_due_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    expected_goods_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    # Delivery fee expected from the recipient (0 when sender-pays).
    expected_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    expected_cod_fee_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    expected_total_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    collected_total_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Goods-money portion of what was collected: this is the rider's
    # cash outstanding basis (brief worked example, D9).
    collected_goods_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    remitted_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Provider reference for COD_MOMO, rider-entered reference for cash.
    reference: Mapped[str | None] = mapped_column(String(160))
    payment_intent_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payment_intents.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    remit_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cap_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CodRemittance(Base):
    """Rider remitting collected goods cash to the platform (MoMo)."""

    __tablename__ = "cod_remittances"
    __table_args__ = (
        CheckConstraint(
            "method IN ('MOMO', 'AGENT')", name="ck_cod_remittances_method"
        ),
        CheckConstraint(
            "amount_pesewas > 0", name="ck_cod_remittances_amount_positive"
        ),
        Index("ix_cod_remittances_rider_created", "rider_id", "created_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="MOMO"
    )
    reference: Mapped[str | None] = mapped_column(String(160))
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class CodRemittanceAllocation(Base):
    """FIFO allocation of a remittance across open collections."""

    __tablename__ = "cod_remittance_allocations"
    __table_args__ = (
        CheckConstraint(
            "amount_pesewas > 0",
            name="ck_cod_remittance_allocations_amount_positive",
        ),
        Index(
            "uq_cod_remittance_allocations_pair",
            "remittance_id",
            "collection_id",
            unique=True,
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    remittance_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("cod_remittances.id", ondelete="CASCADE"),
        nullable=False,
    )
    collection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("cod_collections.id", ondelete="RESTRICT"),
        nullable=False,
    )
    amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = _created_at()


class FeeCharge(Base):
    """A charged cancel/wait/return fee (amounts recorded in slice 5)."""

    __tablename__ = "fee_charges"
    __table_args__ = (
        CheckConstraint(
            f"kind IN ({_in_list(FEE_KINDS)})", name="ck_fee_charges_kind"
        ),
        CheckConstraint(
            f"source IN ({_in_list(FEE_SOURCES)})", name="ck_fee_charges_source"
        ),
        CheckConstraint(
            "state IN ('CHARGED', 'WAIVED')", name="ck_fee_charges_state"
        ),
        CheckConstraint(
            "amount_pesewas >= 0 AND rider_share_pesewas >= 0 AND "
            "rider_share_pesewas <= amount_pesewas",
            name="ck_fee_charges_amounts",
        ),
        Index("ix_fee_charges_order_created", "order_id", "created_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rider_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rider_profiles.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    rider_share_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    state: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="CHARGED"
    )
    ledger_transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="SET NULL"),
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = _created_at()


class Refund(Base):
    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_in_list(REFUND_STATUSES)})",
            name="ck_refunds_status",
        ),
        CheckConstraint("amount_pesewas > 0", name="ck_refunds_amount_positive"),
        Index("ix_refunds_order_created", "order_id", "created_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("courier_orders.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payment_intent_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payment_intents.id", ondelete="SET NULL")
    )
    amount_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="RECORDED"
    )
    provider_reference: Mapped[str | None] = mapped_column(String(160))
    ledger_transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="SET NULL"),
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class PayoutBatch(Base):
    """Rider earnings payout run; execution is behind the provider stub."""

    __tablename__ = "payout_batches"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_in_list(PAYOUT_STATUSES)})",
            name="ck_payout_batches_status",
        ),
        CheckConstraint(
            "total_gross_pesewas >= 0 AND total_cash_offset_pesewas >= 0 AND "
            "total_net_pesewas >= 0",
            name="ck_payout_batches_totals_nonnegative",
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="RECORDED"
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(String(160))
    total_gross_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    # Fee cash already in riders' hands, netted against earnings.
    total_cash_offset_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    total_net_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    created_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160), unique=True, nullable=False
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class PayoutItem(Base):
    __tablename__ = "payout_items"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_in_list(PAYOUT_STATUSES)})",
            name="ck_payout_items_status",
        ),
        CheckConstraint(
            "gross_pesewas >= 0 AND cash_offset_pesewas >= 0 AND "
            "net_pesewas >= 0 AND gross_pesewas = cash_offset_pesewas + net_pesewas",
            name="ck_payout_items_amounts",
        ),
        Index(
            "uq_payout_items_batch_rider", "batch_id", "rider_id", unique=True
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    batch_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("payout_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    rider_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    gross_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    cash_offset_pesewas: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    net_pesewas: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="RECORDED"
    )
    ledger_transaction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = _created_at()


MONEY_TABLES = (
    LedgerTransaction.__table__,
    LedgerEntry.__table__,
    PaymentIntent.__table__,
    PaymentWebhookEvent.__table__,
    CodCollection.__table__,
    CodRemittance.__table__,
    CodRemittanceAllocation.__table__,
    FeeCharge.__table__,
    Refund.__table__,
    PayoutBatch.__table__,
    PayoutItem.__table__,
)
