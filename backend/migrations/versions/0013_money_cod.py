"""Money/COD: ledger, payment intents, COD, fees, refunds, payouts.

Slice 7 (design §5, §7). Append-only double-entry ledger in integer
pesewas, signed idempotent payment webhooks, COD expected/collected/
remitted reconciled per order, rider cash caps/remittance/probation
(Decision D9 settled 2026-12-23 (recommended package) config defaults), fee charges, refunds
and payout batches. Seeds the money.* admin permissions to the admin
role (slice-1 pattern; no implicit administrator shortcut).

Migration is included in the PR but not applied by it; no deployment
is triggered and no live payment provider is wired (fake stub only).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_money_cod"
down_revision = "0012_tracking_share_links"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()


def _id() -> sa.Column:
    return sa.Column(
        "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _created() -> sa.Column:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _updated() -> sa.Column:
    return sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _fk(name: str, target: str, *, nullable: bool = True, unique: bool = False):
    return sa.Column(
        name,
        UUID,
        sa.ForeignKey(target, ondelete="SET NULL" if nullable else "RESTRICT"),
        nullable=nullable,
        unique=unique,
    )


def upgrade() -> None:
    # Cash-COD fee snapshot on quote/order (decision D9 (settled 2026-12-23)).
    op.add_column(
        "courier_quotes",
        sa.Column(
            "cod_fee_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "courier_orders",
        sa.Column(
            "cod_fee_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
    )

    op.create_table(
        "ledger_transactions",
        _id(),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        _fk("order_id", "courier_orders.id"),
        _fk("task_id", "delivery_tasks.id"),
        _fk("rider_id", "rider_profiles.id"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GHS"),
        sa.Column("memo", sa.Text()),
        sa.Column("metadata", JSONB),
        _created(),
        sa.CheckConstraint(
            "currency = 'GHS'", name="ck_ledger_transactions_currency"
        ),
    )
    op.create_index(
        "ix_ledger_transactions_order_created",
        "ledger_transactions",
        ["order_id", "created_at"],
    )
    op.create_index(
        "ix_ledger_transactions_rider_created",
        "ledger_transactions",
        ["rider_id", "created_at"],
    )
    op.create_index(
        "ix_ledger_transactions_kind_created",
        "ledger_transactions",
        ["kind", "created_at"],
    )

    op.create_table(
        "ledger_entries",
        _id(),
        sa.Column(
            "transaction_id",
            UUID,
            sa.ForeignKey("ledger_transactions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("account_key", sa.String(160), nullable=False),
        sa.Column(
            "debit_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "credit_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        _created(),
        sa.CheckConstraint(
            "(debit_pesewas > 0 AND credit_pesewas = 0) OR "
            "(credit_pesewas > 0 AND debit_pesewas = 0)",
            name="ck_ledger_entries_one_side_positive",
        ),
    )
    op.create_index(
        "ix_ledger_entries_account_created",
        "ledger_entries",
        ["account_key", "created_at"],
    )
    op.create_index(
        "ix_ledger_entries_transaction", "ledger_entries", ["transaction_id"]
    )

    op.create_table(
        "payment_intents",
        _id(),
        _fk("order_id", "courier_orders.id", nullable=False),
        sa.Column("purpose", sa.String(30), nullable=False),
        sa.Column("amount_pesewas", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GHS"),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_reference", sa.String(160), unique=True),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="REQUIRES_PAYMENT",
        ),
        sa.Column("payer_phone_e164", sa.String(20)),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        sa.Column("metadata", JSONB),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("captured_at", sa.DateTime(timezone=True)),
        _created(),
        _updated(),
        sa.CheckConstraint(
            "purpose IN ('PREPAID_DELIVERY_FEE', 'DELIVERY_FEE', "
            "'COD_COLLECTION', 'FEE')",
            name="ck_payment_intents_purpose",
        ),
        sa.CheckConstraint(
            "status IN ('REQUIRES_PAYMENT', 'PROCESSING', 'CAPTURED', "
            "'FAILED', 'EXPIRED', 'CANCELLED')",
            name="ck_payment_intents_status",
        ),
        sa.CheckConstraint(
            "amount_pesewas > 0", name="ck_payment_intents_amount_positive"
        ),
        sa.CheckConstraint("currency = 'GHS'", name="ck_payment_intents_currency"),
    )
    op.create_index(
        "ix_payment_intents_order_created",
        "payment_intents",
        ["order_id", "created_at"],
    )
    op.create_index(
        "ix_payment_intents_status_expires",
        "payment_intents",
        ["status", "expires_at"],
    )

    op.create_table(
        "payment_webhook_events",
        _id(),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_event_id", sa.String(160), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False),
        _fk("payment_intent_id", "payment_intents.id"),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("payload", JSONB),
        sa.Column(
            "processed_at", sa.DateTime(timezone=True), nullable=False
        ),
        _created(),
        sa.CheckConstraint(
            "status IN ('PROCESSED', 'IGNORED', 'REJECTED')",
            name="ck_payment_webhook_events_status",
        ),
    )
    op.create_index(
        "uq_payment_webhook_events_provider_event",
        "payment_webhook_events",
        ["provider", "provider_event_id"],
        unique=True,
    )
    op.create_index(
        "ix_payment_webhook_events_intent",
        "payment_webhook_events",
        ["payment_intent_id"],
    )

    op.create_table(
        "cod_collections",
        _id(),
        _fk("order_id", "courier_orders.id", nullable=False, unique=True),
        _fk("task_id", "delivery_tasks.id", nullable=False),
        _fk("rider_id", "rider_profiles.id", nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("expected_goods_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "expected_fee_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "expected_cod_fee_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("expected_total_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "collected_total_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "collected_goods_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "remitted_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("reference", sa.String(160)),
        _fk("payment_intent_id", "payment_intents.id"),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("remit_due_at", sa.DateTime(timezone=True)),
        sa.Column("cap_hit_at", sa.DateTime(timezone=True)),
        _created(),
        _updated(),
        sa.CheckConstraint(
            "method IN ('CASH', 'MOMO')", name="ck_cod_collections_method"
        ),
        sa.CheckConstraint(
            "status IN ('RECORDED', 'PENDING_PROVIDER', "
            "'PARTIALLY_REMITTED', 'REMITTED', 'SETTLED_DIRECT', 'SHORTFALL')",
            name="ck_cod_collections_status",
        ),
        sa.CheckConstraint(
            "expected_goods_pesewas >= 0 AND expected_fee_pesewas >= 0 AND "
            "expected_cod_fee_pesewas >= 0 AND expected_total_pesewas >= 0 AND "
            "collected_total_pesewas >= 0 AND collected_goods_pesewas >= 0 AND "
            "remitted_pesewas >= 0",
            name="ck_cod_collections_amounts_nonnegative",
        ),
        sa.CheckConstraint(
            "remitted_pesewas <= collected_goods_pesewas",
            name="ck_cod_collections_remitted_within_collected",
        ),
    )
    op.create_index(
        "ix_cod_collections_rider_status",
        "cod_collections",
        ["rider_id", "status"],
    )
    op.create_index(
        "ix_cod_collections_status_due",
        "cod_collections",
        ["status", "remit_due_at"],
    )

    op.create_table(
        "cod_remittances",
        _id(),
        _fk("rider_id", "rider_profiles.id", nullable=False),
        sa.Column("amount_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "method", sa.String(10), nullable=False, server_default="MOMO"
        ),
        sa.Column("reference", sa.String(160)),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        _created(),
        sa.CheckConstraint(
            "method IN ('MOMO', 'AGENT')", name="ck_cod_remittances_method"
        ),
        sa.CheckConstraint(
            "amount_pesewas > 0", name="ck_cod_remittances_amount_positive"
        ),
    )
    op.create_index(
        "ix_cod_remittances_rider_created",
        "cod_remittances",
        ["rider_id", "created_at"],
    )

    op.create_table(
        "cod_remittance_allocations",
        _id(),
        sa.Column(
            "remittance_id",
            UUID,
            sa.ForeignKey("cod_remittances.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _fk("collection_id", "cod_collections.id", nullable=False),
        sa.Column("amount_pesewas", sa.Integer(), nullable=False),
        _created(),
        sa.CheckConstraint(
            "amount_pesewas > 0",
            name="ck_cod_remittance_allocations_amount_positive",
        ),
    )
    op.create_index(
        "uq_cod_remittance_allocations_pair",
        "cod_remittance_allocations",
        ["remittance_id", "collection_id"],
        unique=True,
    )

    op.create_table(
        "fee_charges",
        _id(),
        _fk("order_id", "courier_orders.id", nullable=False),
        _fk("rider_id", "rider_profiles.id"),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "rider_share_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column(
            "state", sa.String(10), nullable=False, server_default="CHARGED"
        ),
        _fk("ledger_transaction_id", "ledger_transactions.id"),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        _created(),
        sa.CheckConstraint(
            "kind IN ('CANCEL', 'WAIT', 'RETURN', 'DELIVERY')",
            name="ck_fee_charges_kind",
        ),
        sa.CheckConstraint(
            "source IN ('ESCROW', 'RECEIVABLE', 'CASH_COLLECTION', 'PROVIDER')",
            name="ck_fee_charges_source",
        ),
        sa.CheckConstraint(
            "state IN ('CHARGED', 'WAIVED')", name="ck_fee_charges_state"
        ),
        sa.CheckConstraint(
            "amount_pesewas >= 0 AND rider_share_pesewas >= 0 AND "
            "rider_share_pesewas <= amount_pesewas",
            name="ck_fee_charges_amounts",
        ),
    )
    op.create_index(
        "ix_fee_charges_order_created", "fee_charges", ["order_id", "created_at"]
    )

    op.create_table(
        "refunds",
        _id(),
        _fk("order_id", "courier_orders.id", nullable=False),
        _fk("payment_intent_id", "payment_intents.id"),
        sa.Column("amount_pesewas", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(20), nullable=False, server_default="RECORDED"
        ),
        sa.Column("provider_reference", sa.String(160)),
        _fk("ledger_transaction_id", "ledger_transactions.id"),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        _created(),
        _updated(),
        sa.CheckConstraint(
            "status IN ('RECORDED', 'PROCESSED', 'FAILED')",
            name="ck_refunds_status",
        ),
        sa.CheckConstraint(
            "amount_pesewas > 0", name="ck_refunds_amount_positive"
        ),
    )
    op.create_index(
        "ix_refunds_order_created", "refunds", ["order_id", "created_at"]
    )

    op.create_table(
        "payout_batches",
        _id(),
        sa.Column(
            "status", sa.String(20), nullable=False, server_default="RECORDED"
        ),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_reference", sa.String(160)),
        sa.Column(
            "total_gross_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "total_cash_offset_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "total_net_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        _fk("created_by_user_id", "users.id"),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        _created(),
        _updated(),
        sa.CheckConstraint(
            "status IN ('RECORDED', 'PROCESSING', 'PAID', 'FAILED')",
            name="ck_payout_batches_status",
        ),
        sa.CheckConstraint(
            "total_gross_pesewas >= 0 AND total_cash_offset_pesewas >= 0 AND "
            "total_net_pesewas >= 0",
            name="ck_payout_batches_totals_nonnegative",
        ),
    )

    op.create_table(
        "payout_items",
        _id(),
        sa.Column(
            "batch_id",
            UUID,
            sa.ForeignKey("payout_batches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _fk("rider_id", "rider_profiles.id", nullable=False),
        sa.Column("gross_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "cash_offset_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("net_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "status", sa.String(20), nullable=False, server_default="RECORDED"
        ),
        _fk("ledger_transaction_id", "ledger_transactions.id"),
        _created(),
        sa.CheckConstraint(
            "status IN ('RECORDED', 'PROCESSING', 'PAID', 'FAILED')",
            name="ck_payout_items_status",
        ),
        sa.CheckConstraint(
            "gross_pesewas >= 0 AND cash_offset_pesewas >= 0 AND "
            "net_pesewas >= 0 AND "
            "gross_pesewas = cash_offset_pesewas + net_pesewas",
            name="ck_payout_items_amounts",
        ),
    )
    op.create_index(
        "uq_payout_items_batch_rider",
        "payout_items",
        ["batch_id", "rider_id"],
        unique=True,
    )

    op.execute(
        """
        INSERT INTO permissions (key, description) VALUES
            ('money.reconcile', 'View money reconciliation and COD collections'),
            ('money.payout', 'Create rider payout batches'),
            ('money.refund', 'Issue refunds from captured escrow')
        ON CONFLICT (key) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r
        CROSS JOIN permissions p
        WHERE r.key = 'admin'
          AND p.key IN ('money.reconcile', 'money.payout', 'money.refund')
        ON CONFLICT (role_id, permission_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM role_permissions
        WHERE role_id IN (SELECT id FROM roles WHERE key = 'admin')
          AND permission_id IN (
              SELECT id FROM permissions
              WHERE key IN ('money.reconcile', 'money.payout', 'money.refund')
          )
        """
    )
    op.execute(
        "DELETE FROM permissions WHERE key IN "
        "('money.reconcile', 'money.payout', 'money.refund')"
    )
    op.drop_index("uq_payout_items_batch_rider", table_name="payout_items")
    op.drop_table("payout_items")
    op.drop_table("payout_batches")
    op.drop_index("ix_refunds_order_created", table_name="refunds")
    op.drop_table("refunds")
    op.drop_index("ix_fee_charges_order_created", table_name="fee_charges")
    op.drop_table("fee_charges")
    op.drop_index(
        "uq_cod_remittance_allocations_pair",
        table_name="cod_remittance_allocations",
    )
    op.drop_table("cod_remittance_allocations")
    op.drop_index("ix_cod_remittances_rider_created", table_name="cod_remittances")
    op.drop_table("cod_remittances")
    op.drop_index("ix_cod_collections_status_due", table_name="cod_collections")
    op.drop_index("ix_cod_collections_rider_status", table_name="cod_collections")
    op.drop_table("cod_collections")
    op.drop_index(
        "ix_payment_webhook_events_intent", table_name="payment_webhook_events"
    )
    op.drop_index(
        "uq_payment_webhook_events_provider_event",
        table_name="payment_webhook_events",
    )
    op.drop_table("payment_webhook_events")
    op.drop_index("ix_payment_intents_status_expires", table_name="payment_intents")
    op.drop_index("ix_payment_intents_order_created", table_name="payment_intents")
    op.drop_table("payment_intents")
    op.drop_index("ix_ledger_entries_transaction", table_name="ledger_entries")
    op.drop_index(
        "ix_ledger_entries_account_created", table_name="ledger_entries"
    )
    op.drop_table("ledger_entries")
    op.drop_index(
        "ix_ledger_transactions_kind_created", table_name="ledger_transactions"
    )
    op.drop_index(
        "ix_ledger_transactions_rider_created", table_name="ledger_transactions"
    )
    op.drop_index(
        "ix_ledger_transactions_order_created", table_name="ledger_transactions"
    )
    op.drop_table("ledger_transactions")
    op.drop_column("courier_orders", "cod_fee_pesewas")
    op.drop_column("courier_quotes", "cod_fee_pesewas")
