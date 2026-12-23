"""Seed admin role/permissions and add the admin review audit table.

The first administrator is bootstrapped by granting the seeded ``admin`` role
to a user directly in the database (``user_roles``); there is deliberately no
self-service path to administrator access.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_admin_roles_enforcement"
down_revision = "0006_rider_onboarding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "admin_review_events",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "actor_user_id",
            uuid,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_id", uuid, nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("from_status", sa.String(20), nullable=False),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "entity_type IN ('RIDER', 'MERCHANT')",
            name="ck_admin_review_events_entity_type",
        ),
        sa.CheckConstraint(
            "action IN ('APPROVE', 'REJECT', 'SUSPEND')",
            name="ck_admin_review_events_action",
        ),
    )
    op.create_index(
        "ix_admin_review_events_entity_created",
        "admin_review_events",
        ["entity_type", "entity_id", "created_at"],
    )

    op.execute(
        """
        INSERT INTO roles (key, description)
        VALUES ('admin', 'Platform administrator')
        ON CONFLICT (key) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO permissions (key, description) VALUES
            ('riders.review', 'Review, approve, reject and suspend rider applications'),
            ('merchants.review', 'Review, approve, reject and suspend merchant applications')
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
          AND p.key IN ('riders.review', 'merchants.review')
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
              WHERE key IN ('riders.review', 'merchants.review')
          )
        """
    )
    op.execute(
        "DELETE FROM permissions WHERE key IN ('riders.review', 'merchants.review')"
    )
    op.execute("DELETE FROM roles WHERE key = 'admin'")
    op.drop_index("ix_admin_review_events_entity_created", table_name="admin_review_events")
    op.drop_table("admin_review_events")
