"""Write admin audit rows (slice 8).

Every admin-ops and claims endpoint records what the administrator did
— mutations and sensitive reads — in the same transaction as the work.
Callers own the transaction: flush, never commit.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.modules.admin.models import AdminAuditEvent


def record_admin_audit(
    db: Session,
    *,
    actor_user_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: UUID | None = None,
    reason: str | None = None,
    metadata: dict | None = None,
    now: datetime | None = None,
) -> AdminAuditEvent:
    event = AdminAuditEvent(
        id=uuid4(),
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        reason=reason,
        event_metadata=metadata,
        created_at=now or datetime.now(UTC),
    )
    db.add(event)
    db.flush()
    return event
