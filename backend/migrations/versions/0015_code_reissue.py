"""Sender code reissue rate-limit state on courier_orders.

Adds codes_reissue_count / codes_reissued_at so pickup-code + delivery-PIN
reissue can be capped per order with a cooldown. No code material stored.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015_code_reissue"
down_revision = "0014_claims_admin_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "courier_orders",
        sa.Column(
            "codes_reissue_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "courier_orders",
        sa.Column("codes_reissued_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("courier_orders", "codes_reissued_at")
    op.drop_column("courier_orders", "codes_reissue_count")
