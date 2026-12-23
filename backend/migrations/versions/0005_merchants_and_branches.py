"""Add merchants and merchant branches."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_merchants_and_branches"
down_revision = "0004_customer_profiles_addresses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "merchants",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("owner_user_id", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("legal_name", sa.String(180), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("business_type", sa.String(40), nullable=False),
        sa.Column("registration_number", sa.String(100)),
        sa.Column("tax_identification_number", sa.String(100)),
        sa.Column("contact_email", sa.String(320)),
        sa.Column("contact_phone_e164", sa.String(20), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("rejection_reason", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_by", uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('PENDING', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED')", name="ck_merchants_status"),
    )
    op.create_index("uq_merchants_owner_user", "merchants", ["owner_user_id"], unique=True)
    op.create_index("ix_merchants_owner_created", "merchants", ["owner_user_id", "created_at"])
    op.create_table(
        "merchant_branches",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("merchant_id", uuid, sa.ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("contact_phone_e164", sa.String(20)),
        sa.Column("address_line_1", sa.String(240), nullable=False),
        sa.Column("address_line_2", sa.String(240)),
        sa.Column("area", sa.String(120), nullable=False),
        sa.Column("city", sa.String(120), nullable=False),
        sa.Column("region", sa.String(120), nullable=False, server_default="Greater Accra"),
        sa.Column("country_code", sa.String(2), nullable=False, server_default="GH"),
        sa.Column("latitude", sa.Numeric(9, 6)),
        sa.Column("longitude", sa.Numeric(9, 6)),
        sa.Column("place_id", sa.String(255)),
        sa.Column("opening_hours_note", sa.String(500)),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("(latitude IS NULL AND longitude IS NULL) OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)", name="ck_merchant_branches_coordinate_pair_range"),
    )
    op.create_index("ix_merchant_branches_merchant_active", "merchant_branches", ["merchant_id", "is_active"])


def downgrade() -> None:
    op.drop_index("ix_merchant_branches_merchant_active", table_name="merchant_branches")
    op.drop_table("merchant_branches")
    op.drop_index("ix_merchants_owner_created", table_name="merchants")
    op.drop_index("uq_merchants_owner_user", table_name="merchants")
    op.drop_table("merchants")
