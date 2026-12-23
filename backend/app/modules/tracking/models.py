"""Recipient tracking share links (design §4, slice 6).

A share link is a bearer credential for a read-only, minimal tracking
view: the plain token (``secrets.token_urlsafe``, 256 bits) is shown
exactly once when the link is created/rotated and SMS'd to the
recipient at confirm; only its SHA-256 digest is stored, so a database
leak does not hand out live tracking links. Links expire (config TTL)
and can be revoked/rotated by the sender at any time; at most one
unrevoked link exists per task (partial unique index), so rotating
revokes the old token in the same transaction.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base


class TrackingShareLink(Base):
    __tablename__ = "tracking_share_links"
    __table_args__ = (
        CheckConstraint(
            "audience IN ('RECIPIENT')",
            name="ck_tracking_share_links_audience",
        ),
        CheckConstraint(
            "access_count >= 0",
            name="ck_tracking_share_links_access_count",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_tracking_share_links_expiry_after_creation",
        ),
        # One live (unrevoked) link per task; rotation revokes first.
        Index(
            "uq_tracking_share_links_one_live_per_task",
            "task_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
            sqlite_where=text("revoked_at IS NULL"),
        ),
        Index("ix_tracking_share_links_task_created", "task_id", "created_at"),
        Index("ix_tracking_share_links_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    task_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("delivery_tasks.id", ondelete="CASCADE"), nullable=False
    )
    order_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("courier_orders.id", ondelete="SET NULL")
    )
    audience: Mapped[str] = mapped_column(String(20), nullable=False, server_default="RECIPIENT")
    # SHA-256 hex digest of the plain token; the token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Access bookkeeping so support can see whether a link is being used
    # (and spot a link being hammered) without logging the token.
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
