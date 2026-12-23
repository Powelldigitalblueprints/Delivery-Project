"""Initial application schema baseline."""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "schema_migrations_metadata",
        sa.Column("key", sa.String(length=100), primary_key=True),
        sa.Column("value", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.bulk_insert(
        sa.table("schema_migrations_metadata", sa.column("key", sa.String), sa.column("value", sa.String)),
        [{"key": "baseline", "value": "Project Delivery initial schema baseline"}],
    )


def downgrade() -> None:
    op.drop_table("schema_migrations_metadata")
