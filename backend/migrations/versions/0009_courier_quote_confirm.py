"""Courier quote + confirm: quotes, orders, codes, PIN (slice 3).

Pricing defaults are the aggressive set approved 2026-12-23, held in
settings; each quote snapshots the config it used. No payment processing
(slice 7), no dispatch (slice 4), no declared-value cap yet (decision D4).
Migration is included in the PR but not applied by it; no deployment is
triggered.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_courier_quote_confirm"
down_revision = "0008_delivery_task_core"
branch_labels = None
depends_on = None

_PAYMENT_METHODS = "'MOMO_PREPAID', 'COD_CASH', 'COD_MOMO'"


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "courier_quotes",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "customer_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="QUOTED"),
        sa.Column("sender_name", sa.String(160), nullable=False),
        sa.Column("sender_phone_e164", sa.String(20), nullable=False),
        sa.Column("recipient_name", sa.String(160), nullable=False),
        sa.Column("recipient_phone_e164", sa.String(20), nullable=False),
        sa.Column("pickup_address_text", sa.String(480), nullable=False),
        sa.Column("pickup_area", sa.String(120), nullable=False),
        sa.Column("pickup_city", sa.String(120), nullable=False),
        sa.Column("pickup_landmark", sa.String(240)),
        sa.Column("pickup_ghana_post_gps", sa.String(16)),
        sa.Column("pickup_latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("pickup_longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("dropoff_address_text", sa.String(480), nullable=False),
        sa.Column("dropoff_area", sa.String(120), nullable=False),
        sa.Column("dropoff_city", sa.String(120), nullable=False),
        sa.Column("dropoff_landmark", sa.String(240)),
        sa.Column("dropoff_ghana_post_gps", sa.String(16)),
        sa.Column("dropoff_latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("dropoff_longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("package_category", sa.String(30), nullable=False),
        sa.Column("package_description", sa.String(480), nullable=False),
        sa.Column("package_weight_kg", sa.Numeric(6, 2), nullable=False),
        sa.Column("package_size_band", sa.String(10), nullable=False),
        sa.Column(
            "declared_value_pesewas", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "package_fragile", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("package_photo_key", sa.String(512)),
        sa.Column("attestation_version", sa.String(40), nullable=False),
        sa.Column("attested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "leave_at_door", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("leave_at_door_instruction", sa.Text()),
        sa.Column("leave_at_door_consented_at", sa.DateTime(timezone=True)),
        sa.Column("straight_line_m", sa.Integer(), nullable=False),
        sa.Column("distance_m", sa.Integer(), nullable=False),
        sa.Column("distance_source", sa.String(40), nullable=False),
        sa.Column("pricing_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("delivery_fee_pesewas", sa.Integer(), nullable=False),
        sa.Column("rider_earnings_estimate_pesewas", sa.Integer(), nullable=False),
        sa.Column("cod_amount_pesewas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_collectable_pesewas", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GHS"),
        sa.Column("payment_method", sa.String(20), nullable=False),
        sa.Column("delivery_fee_payer", sa.String(20), nullable=False),
        sa.Column("quoted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_order_id", uuid),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('QUOTED', 'CONFIRMED', 'EXPIRED')",
            name="ck_courier_quotes_status",
        ),
        sa.CheckConstraint(
            f"payment_method IN ({_PAYMENT_METHODS})",
            name="ck_courier_quotes_payment_method",
        ),
        sa.CheckConstraint(
            "delivery_fee_payer IN ('SENDER', 'RECIPIENT')",
            name="ck_courier_quotes_delivery_fee_payer",
        ),
        sa.CheckConstraint(
            "package_category IN ('PARCEL', 'FOOD', 'ELECTRONICS', 'CLOTHING', "
            "'FRAGILE_GOODS', 'OTHER')",
            name="ck_courier_quotes_package_category",
        ),
        sa.CheckConstraint(
            "package_size_band IN ('SMALL', 'MEDIUM', 'LARGE')",
            name="ck_courier_quotes_package_size_band",
        ),
        sa.CheckConstraint(
            "package_weight_kg > 0 AND package_weight_kg <= 15",
            name="ck_courier_quotes_package_weight",
        ),
        sa.CheckConstraint(
            "declared_value_pesewas >= 0 AND cod_amount_pesewas >= 0 "
            "AND delivery_fee_pesewas >= 0 AND total_collectable_pesewas >= 0",
            name="ck_courier_quotes_amounts_nonnegative",
        ),
        sa.CheckConstraint("currency = 'GHS'", name="ck_courier_quotes_currency"),
    )
    op.create_index(
        "ix_courier_quotes_customer_created",
        "courier_quotes",
        ["customer_user_id", "created_at"],
    )
    op.create_table(
        "courier_orders",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("reference", sa.String(16), nullable=False, unique=True),
        sa.Column(
            "customer_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "quote_id",
            uuid,
            sa.ForeignKey("courier_quotes.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "delivery_task_id",
            uuid,
            sa.ForeignKey("delivery_tasks.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("payment_method", sa.String(20), nullable=False),
        sa.Column("payment_state", sa.String(30), nullable=False),
        sa.Column("delivery_fee_pesewas", sa.Integer(), nullable=False),
        sa.Column("cod_amount_pesewas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_collectable_pesewas", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="GHS"),
        sa.Column("pickup_code_hash", sa.String(64), nullable=False),
        sa.Column("delivery_pin_hash", sa.String(64), nullable=False),
        sa.Column(
            "pickup_code_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "delivery_pin_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("codes_generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "pin_sms_enqueued", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("confirm_idempotency_key", sa.String(120)),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            f"payment_method IN ({_PAYMENT_METHODS})",
            name="ck_courier_orders_payment_method",
        ),
        sa.CheckConstraint(
            "payment_state IN ('AWAITING_PREPAYMENT', 'COD_DUE_ON_DELIVERY', "
            "'PAID', 'COLLECTED', 'REFUNDED')",
            name="ck_courier_orders_payment_state",
        ),
        sa.CheckConstraint(
            "cod_amount_pesewas >= 0 AND delivery_fee_pesewas >= 0 "
            "AND total_collectable_pesewas >= 0",
            name="ck_courier_orders_amounts_nonnegative",
        ),
    )
    op.create_index(
        "uq_courier_orders_customer_idempotency_key",
        "courier_orders",
        ["customer_user_id", "confirm_idempotency_key"],
        unique=True,
        postgresql_where=sa.text("confirm_idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_courier_orders_customer_created",
        "courier_orders",
        ["customer_user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_courier_orders_customer_created", table_name="courier_orders")
    op.drop_index(
        "uq_courier_orders_customer_idempotency_key", table_name="courier_orders"
    )
    op.drop_table("courier_orders")
    op.drop_index("ix_courier_quotes_customer_created", table_name="courier_quotes")
    op.drop_table("courier_quotes")
