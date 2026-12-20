"""Add customer profiles and saved addresses."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_customer_profiles_addresses"
down_revision = "0003_notification_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "customer_profiles",
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("first_name", sa.String(80)),
        sa.Column("last_name", sa.String(80)),
        sa.Column("profile_photo_url", sa.String(2048)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "addresses",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("label", sa.String(40), nullable=False),
        sa.Column("recipient_name", sa.String(160), nullable=False),
        sa.Column("recipient_phone_e164", sa.String(20), nullable=False),
        sa.Column("address_line_1", sa.String(240), nullable=False),
        sa.Column("address_line_2", sa.String(240)),
        sa.Column("area", sa.String(120), nullable=False),
        sa.Column("city", sa.String(120), nullable=False),
        sa.Column("region", sa.String(120), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False, server_default="GH"),
        sa.Column("postal_code", sa.String(24)),
        sa.Column("latitude", sa.Numeric(9, 6)),
        sa.Column("longitude", sa.Numeric(9, 6)),
        sa.Column("place_id", sa.String(255)),
        sa.Column("delivery_instructions", sa.Text()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) OR "
            "(latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)",
            name="ck_addresses_coordinate_pair_range",
        ),
        sa.CheckConstraint("country_code = upper(country_code)", name="ck_addresses_country_upper"),
    )
    op.create_index(
        "uq_addresses_one_default_per_user",
        "addresses",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default IS TRUE AND is_active IS TRUE"),
    )
    op.create_index(
        "ix_addresses_user_active_created",
        "addresses",
        ["user_id", "is_active", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_addresses_user_active_created", table_name="addresses")
    op.drop_index("uq_addresses_one_default_per_user", table_name="addresses")
    op.drop_table("addresses")
    op.drop_table("customer_profiles")
