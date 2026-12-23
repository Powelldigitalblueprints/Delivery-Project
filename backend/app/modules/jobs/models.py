"""Contact-reveal audit rows (design §4, decision D7).

Phone numbers are revealed only to the assigned rider (never on the
pre-accept offer card) and every reveal is logged here. Masked calling
through a vendor relay is deferred until volume justifies it (D7).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base


class ContactReveal(Base):
    __tablename__ = "contact_reveals"
    __table_args__ = (
        CheckConstraint(
            "viewer_role IN ('RIDER', 'SENDER')",
            name="ck_contact_reveals_viewer_role",
        ),
        Index("ix_contact_reveals_task_created", "task_id", "created_at"),
        Index("ix_contact_reveals_viewer_created", "viewer_user_id", "created_at"),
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
    viewer_user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewer_role: Mapped[str] = mapped_column(String(20), nullable=False)
    # Comma-separated field names revealed, e.g. "sender_phone,recipient_phone".
    revealed_fields: Mapped[str] = mapped_column(String(240), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
