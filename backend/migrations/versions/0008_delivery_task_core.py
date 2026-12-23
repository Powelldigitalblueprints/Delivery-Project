"""Delivery task core: tasks, state machine storage and event log.

Slice 2 of the courier order + dispatch design. Coordinates are snapshot
columns only; PostGIS geography columns arrive with the dispatch slice.
Migration is included in the PR but not applied by it; no deployment is
triggered.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_delivery_task_core"
down_revision = "0007_admin_roles_enforcement"
branch_labels = None
depends_on = None

_STATUSES = (
    "'DRAFT_QUOTE', 'SEARCHING', 'ASSIGNED', 'ARRIVING_PICKUP', 'PICKED_UP', "
    "'EN_ROUTE', 'ARRIVING_DROPOFF', 'UNABLE_TO_DELIVER', 'RETURNING', "
    "'DELIVERED', 'RETURNED', 'CANCELLED_BY_SENDER', 'CANCELLED_BY_RIDER', "
    "'CANCELLED_BY_SYSTEM', 'EXPIRED_NO_RIDER'"
)
_ACTIVE = (
    "'ARRIVING_DROPOFF', 'ARRIVING_PICKUP', 'ASSIGNED', 'EN_ROUTE', "
    "'PICKED_UP', 'RETURNING', 'UNABLE_TO_DELIVER'"
)


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "delivery_tasks",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_id", uuid),
        sa.Column("status", sa.String(30), nullable=False, server_default="DRAFT_QUOTE"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "assigned_rider_id",
            uuid,
            sa.ForeignKey("rider_profiles.id", ondelete="SET NULL"),
        ),
        sa.Column("pickup_address_text", sa.String(480)),
        sa.Column("pickup_latitude", sa.Numeric(9, 6)),
        sa.Column("pickup_longitude", sa.Numeric(9, 6)),
        sa.Column("dropoff_address_text", sa.String(480)),
        sa.Column("dropoff_latitude", sa.Numeric(9, 6)),
        sa.Column("dropoff_longitude", sa.Numeric(9, 6)),
        sa.Column("proof_type", sa.String(20)),
        sa.Column("proof_photo_key", sa.String(512)),
        sa.Column("searching_started_at", sa.DateTime(timezone=True)),
        sa.Column("assigned_at", sa.DateTime(timezone=True)),
        sa.Column("picked_up_at", sa.DateTime(timezone=True)),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("returned_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="ck_delivery_tasks_status"),
        sa.CheckConstraint(
            "source_type IN ('COURIER', 'MARKETPLACE')",
            name="ck_delivery_tasks_source_type",
        ),
        sa.CheckConstraint(
            "proof_type IS NULL OR proof_type IN ('PIN', 'WITHOUT_PIN', 'RETURN_CODE')",
            name="ck_delivery_tasks_proof_type",
        ),
        sa.CheckConstraint("version >= 0", name="ck_delivery_tasks_version"),
        sa.CheckConstraint(
            "(pickup_latitude IS NULL AND pickup_longitude IS NULL) OR "
            "(pickup_latitude BETWEEN -90 AND 90 AND "
            "pickup_longitude BETWEEN -180 AND 180)",
            name="ck_delivery_tasks_pickup_coordinate_pair_range",
        ),
        sa.CheckConstraint(
            "(dropoff_latitude IS NULL AND dropoff_longitude IS NULL) OR "
            "(dropoff_latitude BETWEEN -90 AND 90 AND "
            "dropoff_longitude BETWEEN -180 AND 180)",
            name="ck_delivery_tasks_dropoff_coordinate_pair_range",
        ),
    )
    op.create_index(
        "uq_delivery_tasks_one_active_per_rider",
        "delivery_tasks",
        ["assigned_rider_id"],
        unique=True,
        postgresql_where=sa.text(
            f"assigned_rider_id IS NOT NULL AND status IN ({_ACTIVE})"
        ),
    )
    op.create_index(
        "ix_delivery_tasks_status_created", "delivery_tasks", ["status", "created_at"]
    )
    op.create_index(
        "ix_delivery_tasks_source", "delivery_tasks", ["source_type", "source_id"]
    )

    op.create_table(
        "delivery_events",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column(
            "task_id",
            uuid,
            sa.ForeignKey("delivery_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column(
            "actor_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("from_status", sa.String(30)),
        sa.Column("to_status", sa.String(30), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("idempotency_key", sa.String(120)),
        sa.Column("metadata", postgresql.JSONB()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "actor_type IN ('SENDER', 'RIDER', 'MERCHANT', 'ADMIN', 'SYSTEM')",
            name="ck_delivery_events_actor_type",
        ),
        sa.CheckConstraint(
            f"from_status IS NULL OR from_status IN ({_STATUSES})",
            name="ck_delivery_events_from_status",
        ),
        sa.CheckConstraint(
            f"to_status IN ({_STATUSES})",
            name="ck_delivery_events_to_status",
        ),
    )
    op.create_index(
        "uq_delivery_events_task_idempotency_key",
        "delivery_events",
        ["task_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "uq_delivery_events_task_seq", "delivery_events", ["task_id", "seq"], unique=True
    )
    op.create_index(
        "ix_delivery_events_task_created", "delivery_events", ["task_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_delivery_events_task_created", table_name="delivery_events")
    op.drop_index("uq_delivery_events_task_seq", table_name="delivery_events")
    op.drop_index("uq_delivery_events_task_idempotency_key", table_name="delivery_events")
    op.drop_table("delivery_events")
    op.drop_index("ix_delivery_tasks_source", table_name="delivery_tasks")
    op.drop_index("ix_delivery_tasks_status_created", table_name="delivery_tasks")
    op.drop_index("uq_delivery_tasks_one_active_per_rider", table_name="delivery_tasks")
    op.drop_table("delivery_tasks")
