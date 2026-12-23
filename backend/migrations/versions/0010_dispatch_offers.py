"""Dispatch: rider availability/location, offers, PostGIS (slice 4).

Decision D5 (2026-12-23): sequential offers, 25s expiry, rings 2/4/7 km,
10-minute no-rider expiry — held in settings config, not in schema.
First real PostGIS use: geography generated columns + GiST indexes on
rider last-known position and task pickup. Migration is included in the
PR but not applied by it; no deployment is triggered.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_dispatch_offers"
down_revision = "0009_courier_quote_confirm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid = postgresql.UUID(as_uuid=True)
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "rider_availability",
        sa.Column(
            "rider_id",
            uuid,
            sa.ForeignKey("rider_profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("is_online", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("online_since", sa.DateTime(timezone=True)),
        sa.Column("idle_since", sa.DateTime(timezone=True)),
        sa.Column("last_latitude", sa.Numeric(9, 6)),
        sa.Column("last_longitude", sa.Numeric(9, 6)),
        sa.Column("last_accuracy_m", sa.Integer()),
        sa.Column("last_location_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "(last_latitude IS NULL AND last_longitude IS NULL) OR "
            "(last_latitude BETWEEN -90 AND 90 AND "
            "last_longitude BETWEEN -180 AND 180)",
            name="ck_rider_availability_coordinate_pair_range",
        ),
    )
    op.execute(
        "ALTER TABLE rider_availability ADD COLUMN location_geography "
        "geography(Point, 4326) GENERATED ALWAYS AS ("
        "CASE WHEN last_latitude IS NULL OR last_longitude IS NULL THEN NULL "
        "ELSE ST_SetSRID(ST_MakePoint(last_longitude, last_latitude), 4326)::geography "
        "END) STORED"
    )
    op.execute(
        "CREATE INDEX ix_rider_availability_location_geography "
        "ON rider_availability USING GIST (location_geography)"
    )
    op.create_index(
        "ix_rider_availability_online_location",
        "rider_availability",
        ["is_online", "last_location_at"],
    )

    op.create_table(
        "rider_locations",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "rider_id",
            uuid,
            sa.ForeignKey("rider_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("latitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("longitude", sa.Numeric(9, 6), nullable=False),
        sa.Column("accuracy_m", sa.Integer()),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180",
            name="ck_rider_locations_coordinate_range",
        ),
    )
    op.create_index(
        "ix_rider_locations_rider_recorded",
        "rider_locations",
        ["rider_id", "recorded_at"],
    )

    op.create_table(
        "dispatch_offers",
        sa.Column("id", uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "task_id",
            uuid,
            sa.ForeignKey("delivery_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "rider_id",
            uuid,
            sa.ForeignKey("rider_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="OFFERED"),
        sa.Column("ring_m", sa.Integer(), nullable=False),
        sa.Column("distance_m", sa.Integer()),
        sa.Column("offered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True)),
        sa.Column("decline_reason", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('OFFERED', 'ACCEPTED', 'DECLINED', 'EXPIRED', 'CANCELLED')",
            name="ck_dispatch_offers_status",
        ),
        sa.CheckConstraint("ring_m > 0", name="ck_dispatch_offers_ring_positive"),
        sa.CheckConstraint(
            "distance_m IS NULL OR distance_m >= 0",
            name="ck_dispatch_offers_distance_nonnegative",
        ),
    )
    op.create_index(
        "uq_dispatch_offers_one_live_per_task",
        "dispatch_offers",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index(
        "uq_dispatch_offers_one_live_per_rider",
        "dispatch_offers",
        ["rider_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OFFERED'"),
    )
    op.create_index(
        "ix_dispatch_offers_task_status", "dispatch_offers", ["task_id", "status"]
    )
    op.create_index(
        "ix_dispatch_offers_rider_status", "dispatch_offers", ["rider_id", "status"]
    )
    op.create_index(
        "ix_dispatch_offers_status_expires",
        "dispatch_offers",
        ["status", "expires_at"],
    )

    op.execute(
        "ALTER TABLE delivery_tasks ADD COLUMN pickup_geography "
        "geography(Point, 4326) GENERATED ALWAYS AS ("
        "CASE WHEN pickup_latitude IS NULL OR pickup_longitude IS NULL THEN NULL "
        "ELSE ST_SetSRID(ST_MakePoint(pickup_longitude, pickup_latitude), 4326)::geography "
        "END) STORED"
    )
    op.execute(
        "CREATE INDEX ix_delivery_tasks_pickup_geography "
        "ON delivery_tasks USING GIST (pickup_geography)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_delivery_tasks_pickup_geography")
    op.drop_column("delivery_tasks", "pickup_geography")
    op.drop_table("dispatch_offers")
    op.drop_table("rider_locations")
    op.drop_table("rider_availability")
