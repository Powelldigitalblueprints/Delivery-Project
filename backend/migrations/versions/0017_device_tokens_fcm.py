"""Native (FCM) device tokens + push_outbox device_token_id.

device_tokens: one row per native-app device, token unique by
sha256 hash (same pattern as push_subscriptions). push_outbox gains
a nullable device_token_id so offer/assigned/delivered events queue
one row per channel device in the same transaction; SET NULL on
token prune (FCM UNREGISTERED) keeps the audit row. No credential
material in the database: FCM credentials live only in env.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017_device_tokens_fcm"
down_revision = "0016_web_push"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "device_tokens",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "user_id", uuid,
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "platform IN ('android', 'ios')", name="ck_device_tokens_platform"
        ),
    )
    op.create_index(
        "uq_device_tokens_token_hash", "device_tokens",
        ["token_hash"], unique=True,
    )
    op.create_index(
        "ix_device_tokens_user", "device_tokens",
        ["user_id", "created_at"],
    )
    op.add_column(
        "push_outbox",
        sa.Column(
            "device_token_id", uuid,
            sa.ForeignKey("device_tokens.id", ondelete="SET NULL"),
        ),
    )
    op.create_index(
        "ix_push_outbox_device_token", "push_outbox", ["device_token_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_push_outbox_device_token", table_name="push_outbox")
    op.drop_column("push_outbox", "device_token_id")
    op.drop_index("ix_device_tokens_user", table_name="device_tokens")
    op.drop_index("uq_device_tokens_token_hash", table_name="device_tokens")
    op.drop_table("device_tokens")
