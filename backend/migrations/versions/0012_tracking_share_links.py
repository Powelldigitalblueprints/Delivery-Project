"""Tracking share links (slice 6, design §4).

Recipient share-link tokens are stored only as SHA-256 digests;
links expire and can be revoked/rotated by the sender, with at most
one unrevoked link per delivery task. Migration is included in the
PR but not applied by it; no deployment is triggered.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012_tracking_share_links"
down_revision = "0011_rider_job_flow"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)

    op.create_table(
        "tracking_share_links",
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
            "audience", sa.String(20), nullable=False, server_default="RECIPIENT"
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_by_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "access_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.CheckConstraint(
            "audience IN ('RECIPIENT')",
            name="ck_tracking_share_links_audience",
        ),
        sa.CheckConstraint(
            "access_count >= 0",
            name="ck_tracking_share_links_access_count",
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_tracking_share_links_expiry_after_creation",
        ),
    )
    op.create_index(
        "uq_tracking_share_links_one_live_per_task",
        "tracking_share_links",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_tracking_share_links_task_created",
        "tracking_share_links",
        ["task_id", "created_at"],
    )
    op.create_index(
        "ix_tracking_share_links_expires", "tracking_share_links", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_tracking_share_links_expires", table_name="tracking_share_links")
    op.drop_index(
        "ix_tracking_share_links_task_created", table_name="tracking_share_links"
    )
    op.drop_index(
        "uq_tracking_share_links_one_live_per_task",
        table_name="tracking_share_links",
    )
    op.drop_table("tracking_share_links")
