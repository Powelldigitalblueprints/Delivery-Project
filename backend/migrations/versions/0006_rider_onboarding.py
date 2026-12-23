"""Add rider profiles, vehicles and verification documents."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_rider_onboarding"
down_revision = "0005_merchants_and_branches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "rider_profiles",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", uuid, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("first_name", sa.String(80), nullable=False),
        sa.Column("last_name", sa.String(80), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=False),
        sa.Column("emergency_contact_name", sa.String(160), nullable=False),
        sa.Column("emergency_contact_phone_e164", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("rejection_reason", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_by", uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('PENDING', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED')",
            name="ck_rider_profiles_status",
        ),
    )
    op.create_index("uq_rider_profiles_user", "rider_profiles", ["user_id"], unique=True)
    op.create_index("ix_rider_profiles_status_created", "rider_profiles", ["status", "created_at"])

    op.create_table(
        "rider_vehicles",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("rider_id", uuid, sa.ForeignKey("rider_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vehicle_type", sa.String(20), nullable=False),
        sa.Column("make", sa.String(80), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("colour", sa.String(40), nullable=False),
        sa.Column("registration_number", sa.String(30), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "vehicle_type IN ('MOTORCYCLE', 'CAR', 'VAN', 'BICYCLE')",
            name="ck_rider_vehicles_type",
        ),
    )
    op.create_index("ix_rider_vehicles_rider_active", "rider_vehicles", ["rider_id", "is_active"])

    op.create_table(
        "rider_documents",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("rider_id", uuid, sa.ForeignKey("rider_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_type", sa.String(30), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("expires_on", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("review_note", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_by", uuid, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "document_type IN ('GOVERNMENT_ID', 'DRIVERS_LICENCE', 'VEHICLE_REGISTRATION', "
            "'VEHICLE_INSURANCE', 'PROFILE_PHOTO')",
            name="ck_rider_documents_type",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED')",
            name="ck_rider_documents_status",
        ),
    )
    op.create_index("ix_rider_documents_rider_status", "rider_documents", ["rider_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_rider_documents_rider_status", table_name="rider_documents")
    op.drop_table("rider_documents")
    op.drop_index("ix_rider_vehicles_rider_active", table_name="rider_vehicles")
    op.drop_table("rider_vehicles")
    op.drop_index("ix_rider_profiles_status_created", table_name="rider_profiles")
    op.drop_index("uq_rider_profiles_user", table_name="rider_profiles")
    op.drop_table("rider_profiles")
