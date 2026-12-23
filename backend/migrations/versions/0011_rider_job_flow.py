"""Rider job flow: stage stamps, code lockouts, cancel fee, reveals (slice 5).

Decisions D7 (reveal-after-assignment, logged) and D10 (without-PIN
with photo+reason, flagged). The D2 cancel fee is recorded here;
charging it is slice 7. Migration is included in the PR but not
applied by it; no deployment is triggered.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_rider_job_flow"
down_revision = "0010_dispatch_offers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)

    for column in (
        "arriving_pickup_at",
        "arriving_dropoff_at",
        "unable_at",
        "returning_at",
    ):
        op.add_column(
            "delivery_tasks", sa.Column(column, sa.DateTime(timezone=True))
        )

    op.add_column(
        "courier_orders",
        sa.Column("pickup_code_locked_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "courier_orders",
        sa.Column("delivery_pin_locked_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "courier_orders",
        sa.Column(
            "cancel_fee_pesewas",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "courier_orders",
        sa.Column(
            "cancel_fee_state",
            sa.String(20),
            nullable=False,
            server_default="NONE",
        ),
    )
    op.add_column(
        "courier_orders", sa.Column("cancelled_at", sa.DateTime(timezone=True))
    )
    op.create_check_constraint(
        "ck_courier_orders_cancel_fee_state",
        "courier_orders",
        "cancel_fee_state IN ('NONE', 'RECORDED_UNPAID', 'CHARGED', 'WAIVED')",
    )
    op.create_check_constraint(
        "ck_courier_orders_cancel_fee_nonnegative",
        "courier_orders",
        "cancel_fee_pesewas >= 0",
    )

    op.create_table(
        "contact_reveals",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "task_id",
            uuid,
            sa.ForeignKey("delivery_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "order_id",
            uuid,
            sa.ForeignKey("courier_orders.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "viewer_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("viewer_role", sa.String(20), nullable=False),
        sa.Column("revealed_fields", sa.String(240), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "viewer_role IN ('RIDER', 'SENDER')",
            name="ck_contact_reveals_viewer_role",
        ),
    )
    op.create_index(
        "ix_contact_reveals_task_created", "contact_reveals", ["task_id", "created_at"]
    )
    op.create_index(
        "ix_contact_reveals_viewer_created",
        "contact_reveals",
        ["viewer_user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_contact_reveals_viewer_created", table_name="contact_reveals")
    op.drop_index("ix_contact_reveals_task_created", table_name="contact_reveals")
    op.drop_table("contact_reveals")
    op.drop_constraint(
        "ck_courier_orders_cancel_fee_nonnegative", "courier_orders", type_="check"
    )
    op.drop_constraint(
        "ck_courier_orders_cancel_fee_state", "courier_orders", type_="check"
    )
    for column in (
        "cancelled_at",
        "cancel_fee_state",
        "cancel_fee_pesewas",
        "delivery_pin_locked_at",
        "pickup_code_locked_at",
    ):
        op.drop_column("courier_orders", column)
    for column in (
        "returning_at",
        "unable_at",
        "arriving_dropoff_at",
        "arriving_pickup_at",
    ):
        op.drop_column("delivery_tasks", column)
