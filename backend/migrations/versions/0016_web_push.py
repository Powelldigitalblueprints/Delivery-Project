"""Web Push (VAPID) subscriptions + transactional push outbox.

push_subscriptions: one row per browser/device, endpoint unique by
sha256 hash. push_outbox: one row per device per event
(RIDER_OFFER / RIDER_ASSIGNED / DELIVERED), written in the same
transaction as the state change and sent by the push worker.
No key material in the database: VAPID keys live only in env.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_web_push"
down_revision = "0015_code_reissue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "push_subscriptions",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "user_id", uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("endpoint_hash", sa.String(64), nullable=False),
        sa.Column("p256dh", sa.String(255), nullable=False),
        sa.Column("auth", sa.String(255), nullable=False),
        sa.Column("user_agent", sa.String(512)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_push_subscriptions_endpoint_hash", "push_subscriptions",
        ["endpoint_hash"], unique=True,
    )
    op.create_index(
        "ix_push_subscriptions_user", "push_subscriptions",
        ["user_id", "created_at"],
    )
    op.create_table(
        "push_outbox",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "subscription_id", uuid,
            sa.ForeignKey("push_subscriptions.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "user_id", uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("dedupe_key", sa.String(160), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("urgency", sa.String(10), nullable=False, server_default="normal"),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False, server_default="3600"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "event_type IN ('RIDER_OFFER', 'RIDER_ASSIGNED', 'DELIVERED')",
            name="ck_push_outbox_event_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'SENT', 'FAILED', 'EXPIRED')",
            name="ck_push_outbox_status",
        ),
        sa.CheckConstraint(
            "urgency IN ('very-low', 'low', 'normal', 'high')",
            name="ck_push_outbox_urgency",
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND max_attempts BETWEEN 1 AND 10",
            name="ck_push_outbox_attempts",
        ),
        sa.CheckConstraint("ttl_seconds >= 0", name="ck_push_outbox_ttl"),
    )
    op.create_index(
        "uq_push_outbox_dedupe_key", "push_outbox", ["dedupe_key"], unique=True
    )
    op.create_index(
        "ix_push_outbox_ready", "push_outbox",
        ["status", "available_at", "created_at"],
    )
    op.create_index(
        "ix_push_outbox_locked", "push_outbox", ["status", "locked_at"]
    )
    op.create_index(
        "ix_push_outbox_user_created", "push_outbox", ["user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_push_outbox_user_created", table_name="push_outbox")
    op.drop_index("ix_push_outbox_locked", table_name="push_outbox")
    op.drop_index("ix_push_outbox_ready", table_name="push_outbox")
    op.drop_index("uq_push_outbox_dedupe_key", table_name="push_outbox")
    op.drop_table("push_outbox")
    op.drop_index("ix_push_subscriptions_user", table_name="push_subscriptions")
    op.drop_index(
        "uq_push_subscriptions_endpoint_hash", table_name="push_subscriptions"
    )
    op.drop_table("push_subscriptions")
