"""Claims, ratings and admin ops.

Slice 8 (design §5 liability, §8). Adds declared-value protection
selection/fee snapshots on courier quotes/orders (decision D4 (settled 2026-12-23)
recommended defaults in config), the claims + claim_events tables
(one claim per order, reserve-funded approval into the slice-7
ledger), admin_audit_events, without_pin_reviews, canned_message_logs
and delivery_ratings. Seeds the claims.*/deliveries.* admin
permissions to the admin role (slice-1 pattern; no implicit
administrator shortcut).

Migration is included in the PR but not applied by it; no deployment
is triggered and no live provider is wired.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_claims_admin_ops"
down_revision = "0013_money_cod"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()

_PERMISSIONS = (
    "claims.review",
    "claims.pay",
    "deliveries.ops",
    "deliveries.audit",
)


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


def _fk(name: str, target: str, *, nullable: bool = True, ondelete: str | None = None):
    if ondelete is None:
        ondelete = "SET NULL" if nullable else "RESTRICT"
    return sa.Column(
        name,
        UUID,
        sa.ForeignKey(target, ondelete=ondelete),
        nullable=nullable,
    )


def upgrade() -> None:
    # Declared-value protection snapshot (decision D4 (settled 2026-12-23)).
    for table in ("courier_quotes", "courier_orders"):
        op.add_column(
            table,
            sa.Column(
                "protection_selected",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
        op.add_column(
            table,
            sa.Column(
                "protection_fee_pesewas",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
        )
        op.create_check_constraint(
            f"ck_{table}_protection_fee_nonnegative",
            table,
            "protection_fee_pesewas >= 0",
        )

    op.create_table(
        "claims",
        _id(),
        _fk("order_id", "courier_orders.id", nullable=False),
        _fk("task_id", "delivery_tasks.id", nullable=False),
        _fk("claimant_user_id", "users.id", nullable=False),
        sa.Column("claim_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="SUBMITTED"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("claimed_amount_pesewas", sa.Integer(), nullable=False),
        sa.Column("declared_value_pesewas", sa.Integer(), nullable=False),
        sa.Column(
            "protection_selected",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "protection_fee_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("cover_cap_pesewas", sa.Integer(), nullable=False),
        sa.Column("delivery_fee_pesewas", sa.Integer(), nullable=False),
        sa.Column("evidence_photo_keys", JSONB, nullable=False),
        sa.Column("proof_of_value_key", sa.String(512)),
        sa.Column("window_anchor_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idempotency_key", sa.String(120)),
        _fk("reviewed_by_user_id", "users.id"),
        sa.Column("review_started_at", sa.DateTime(timezone=True)),
        sa.Column("approved_goods_pesewas", sa.Integer()),
        sa.Column("approved_fee_refund_pesewas", sa.Integer()),
        sa.Column("approved_total_pesewas", sa.Integer()),
        sa.Column(
            "reserve_draw_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "platform_shortfall_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        _fk("approval_ledger_transaction_id", "ledger_transactions.id"),
        sa.Column("rejection_reason", sa.Text()),
        sa.Column("rejected_at", sa.DateTime(timezone=True)),
        sa.Column("payout_method", sa.String(20)),
        sa.Column("payout_reference", sa.String(160)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        _fk("payout_ledger_transaction_id", "ledger_transactions.id"),
        _created(),
        _updated(),
        sa.CheckConstraint(
            "claim_type IN ('DAMAGE', 'LOSS')", name="ck_claims_claim_type"
        ),
        sa.CheckConstraint(
            "status IN ('SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'PAID')",
            name="ck_claims_status",
        ),
        sa.CheckConstraint(
            "claimed_amount_pesewas > 0 AND declared_value_pesewas >= 0 "
            "AND cover_cap_pesewas >= 0 AND delivery_fee_pesewas >= 0 "
            "AND protection_fee_pesewas >= 0",
            name="ck_claims_amounts",
        ),
        sa.CheckConstraint(
            "(approved_goods_pesewas IS NULL OR approved_goods_pesewas >= 0) "
            "AND (approved_fee_refund_pesewas IS NULL "
            "OR approved_fee_refund_pesewas >= 0) "
            "AND (approved_total_pesewas IS NULL OR approved_total_pesewas > 0) "
            "AND reserve_draw_pesewas >= 0 AND platform_shortfall_pesewas >= 0",
            name="ck_claims_approved_amounts",
        ),
    )
    op.create_index("uq_claims_one_per_order", "claims", ["order_id"], unique=True)
    op.create_index(
        "uq_claims_claimant_idempotency_key",
        "claims",
        ["claimant_user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index("ix_claims_status_created", "claims", ["status", "created_at"])
    op.create_index(
        "ix_claims_claimant_created", "claims", ["claimant_user_id", "created_at"]
    )

    op.create_table(
        "claim_events",
        _id(),
        sa.Column("seq", sa.Integer(), nullable=False),
        _fk("claim_id", "claims.id", nullable=False, ondelete="CASCADE"),
        sa.Column("actor_type", sa.String(20), nullable=False),
        _fk("actor_user_id", "users.id"),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("metadata", JSONB),
        _created(),
        sa.CheckConstraint(
            "actor_type IN ('SENDER', 'ADMIN', 'SYSTEM')",
            name="ck_claim_events_actor_type",
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN "
            "('SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'PAID')",
            name="ck_claim_events_from_status",
        ),
        sa.CheckConstraint(
            "to_status IN ('SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'PAID')",
            name="ck_claim_events_to_status",
        ),
    )
    op.create_index(
        "uq_claim_events_claim_seq", "claim_events", ["claim_id", "seq"], unique=True
    )
    op.create_index(
        "ix_claim_events_claim_created", "claim_events", ["claim_id", "created_at"]
    )

    op.create_table(
        "admin_audit_events",
        _id(),
        _fk("actor_user_id", "users.id"),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("entity_type", sa.String(30), nullable=False),
        sa.Column("entity_id", UUID),
        sa.Column("reason", sa.Text()),
        sa.Column("metadata", JSONB),
        _created(),
    )
    op.create_index(
        "ix_admin_audit_events_actor_created",
        "admin_audit_events",
        ["actor_user_id", "created_at"],
    )
    op.create_index(
        "ix_admin_audit_events_entity_created",
        "admin_audit_events",
        ["entity_type", "entity_id", "created_at"],
    )
    op.create_index(
        "ix_admin_audit_events_action_created",
        "admin_audit_events",
        ["action", "created_at"],
    )

    op.create_table(
        "without_pin_reviews",
        _id(),
        _fk("task_id", "delivery_tasks.id", nullable=False),
        _fk("order_id", "courier_orders.id"),
        sa.Column("disposition", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        _fk("reviewed_by_user_id", "users.id"),
        _created(),
        sa.CheckConstraint(
            "disposition IN ('ACCEPTED', 'ESCALATED', 'INVALID_PROOF')",
            name="ck_without_pin_reviews_disposition",
        ),
    )
    op.create_index(
        "uq_without_pin_reviews_one_per_task",
        "without_pin_reviews",
        ["task_id"],
        unique=True,
    )
    op.create_index(
        "ix_without_pin_reviews_created", "without_pin_reviews", ["created_at"]
    )

    op.create_table(
        "canned_message_logs",
        _id(),
        _fk("task_id", "delivery_tasks.id", nullable=False, ondelete="CASCADE"),
        _fk("order_id", "courier_orders.id"),
        _fk("sender_user_id", "users.id", nullable=False, ondelete="CASCADE"),
        sa.Column("sender_role", sa.String(20), nullable=False),
        sa.Column("recipient_role", sa.String(20), nullable=False),
        sa.Column("template_key", sa.String(60), nullable=False),
        sa.Column("notification_id", UUID),
        _created(),
        sa.CheckConstraint(
            "sender_role IN ('RIDER', 'SENDER')",
            name="ck_canned_message_logs_sender_role",
        ),
        sa.CheckConstraint(
            "recipient_role IN ('RECIPIENT', 'SENDER')",
            name="ck_canned_message_logs_recipient_role",
        ),
    )
    op.create_index(
        "ix_canned_message_logs_task_created",
        "canned_message_logs",
        ["task_id", "created_at"],
    )
    op.create_index(
        "ix_canned_message_logs_task_template_created",
        "canned_message_logs",
        ["task_id", "template_key", "created_at"],
    )

    op.create_table(
        "delivery_ratings",
        _id(),
        _fk("task_id", "delivery_tasks.id", nullable=False),
        _fk("order_id", "courier_orders.id", nullable=False),
        _fk("rider_id", "rider_profiles.id"),
        _fk("sender_user_id", "users.id", nullable=False, ondelete="CASCADE"),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("comment", sa.String(1000)),
        _created(),
        sa.CheckConstraint("stars BETWEEN 1 AND 5", name="ck_delivery_ratings_stars"),
    )
    op.create_index(
        "uq_delivery_ratings_one_per_task", "delivery_ratings", ["task_id"], unique=True
    )
    op.create_index(
        "ix_delivery_ratings_rider_created",
        "delivery_ratings",
        ["rider_id", "created_at"],
    )

    op.execute(
        """
        INSERT INTO permissions (key, description) VALUES
            ('claims.review', 'Review, approve and reject damage/loss claims'),
            ('claims.pay', 'Pay approved claims'),
            ('deliveries.ops', 'Unlock codes, force transitions, without-PIN queue'),
            ('deliveries.audit', 'View contact-reveal audit log')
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
          AND p.key IN (
              'claims.review', 'claims.pay', 'deliveries.ops', 'deliveries.audit'
          )
        ON CONFLICT (role_id, permission_id) DO NOTHING
        """
    )


def downgrade() -> None:
    keys = ", ".join(f"'{key}'" for key in _PERMISSIONS)
    op.execute(
        f"""
        DELETE FROM role_permissions
        WHERE role_id IN (SELECT id FROM roles WHERE key = 'admin')
          AND permission_id IN (
              SELECT id FROM permissions WHERE key IN ({keys})
          )
        """
    )
    op.execute(f"DELETE FROM permissions WHERE key IN ({keys})")
    op.drop_index("ix_delivery_ratings_rider_created", table_name="delivery_ratings")
    op.drop_index("uq_delivery_ratings_one_per_task", table_name="delivery_ratings")
    op.drop_table("delivery_ratings")
    op.drop_index(
        "ix_canned_message_logs_task_template_created",
        table_name="canned_message_logs",
    )
    op.drop_index(
        "ix_canned_message_logs_task_created", table_name="canned_message_logs"
    )
    op.drop_table("canned_message_logs")
    op.drop_index("ix_without_pin_reviews_created", table_name="without_pin_reviews")
    op.drop_index(
        "uq_without_pin_reviews_one_per_task", table_name="without_pin_reviews"
    )
    op.drop_table("without_pin_reviews")
    op.drop_index(
        "ix_admin_audit_events_action_created", table_name="admin_audit_events"
    )
    op.drop_index(
        "ix_admin_audit_events_entity_created", table_name="admin_audit_events"
    )
    op.drop_index(
        "ix_admin_audit_events_actor_created", table_name="admin_audit_events"
    )
    op.drop_table("admin_audit_events")
    op.drop_index("ix_claim_events_claim_created", table_name="claim_events")
    op.drop_index("uq_claim_events_claim_seq", table_name="claim_events")
    op.drop_table("claim_events")
    op.drop_index("ix_claims_claimant_created", table_name="claims")
    op.drop_index("ix_claims_status_created", table_name="claims")
    op.drop_index("uq_claims_claimant_idempotency_key", table_name="claims")
    op.drop_index("uq_claims_one_per_order", table_name="claims")
    op.drop_table("claims")
    for table in ("courier_orders", "courier_quotes"):
        op.drop_constraint(
            f"ck_{table}_protection_fee_nonnegative", table, type_="check"
        )
        op.drop_column(table, "protection_fee_pesewas")
        op.drop_column(table, "protection_selected")
