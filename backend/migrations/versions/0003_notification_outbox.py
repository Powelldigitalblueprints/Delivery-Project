"""Add encrypted notification outbox for durable SMS delivery."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_notification_outbox"
down_revision = "0002_identity_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "notification_outbox",
        sa.Column("id", uuid, primary_key=True),
        sa.Column("channel", sa.String(12), nullable=False, server_default="SMS"),
        sa.Column("recipient", sa.String(320), nullable=False),
        sa.Column("encrypted_payload", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("channel IN ('SMS')", name="ck_notification_outbox_channel"),
        sa.CheckConstraint("status IN ('PENDING', 'PROCESSING', 'SENT', 'FAILED')", name="ck_notification_outbox_status"),
        sa.CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10", name="ck_notification_outbox_attempts"),
    )
    op.create_index("ix_notification_outbox_ready", "notification_outbox", ["status", "available_at", "created_at"])
    op.create_index("ix_notification_outbox_locked", "notification_outbox", ["status", "locked_at"])


def downgrade() -> None:
    op.drop_index("ix_notification_outbox_locked", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_ready", table_name="notification_outbox")
    op.drop_table("notification_outbox")
