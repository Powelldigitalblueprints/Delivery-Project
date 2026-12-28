"""Canned messages + delivery rating (design §4/§6/§8, slice 8).

Canned messages are fixed templates sent through the existing SMS
outbox in the same transaction as the log row — no free-text chat in
v1, no phone numbers exchanged, no PIN in any template. Only the
sender (order owner) and the assigned rider may send, only while the
delivery is live, and the same template cannot repeat on one task
inside the cooldown (anti-spam). Rating is the sender's one 1-5 star
rating after delivery (DELIVERED only); re-rating updates the
same row (idempotent create-or-update, one rating per delivery).

Callers own the transaction: flush, never commit.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.state_machine import TERMINAL_STATUSES, DeliveryStatus
from app.modules.identity.models import User
from app.modules.identity.notifications import enqueue_sms
from app.modules.jobs.models import CannedMessageLog, DeliveryRating
from app.modules.riders.models import RiderProfile

CANNED_COOLDOWN_SECONDS = 60


@dataclass(frozen=True)
class CannedTemplate:
    key: str
    sender_role: str  # RIDER | SENDER
    recipient_role: str  # RECIPIENT | SENDER
    text: str  # {reference} is substituted; never a phone number or PIN


CANNED_TEMPLATES: dict[str, CannedTemplate] = {
    template.key: template
    for template in (
        CannedTemplate(
            "RIDER_OUTSIDE", "RIDER", "RECIPIENT",
            "Project Delivery: your rider is outside with package "
            "{reference}. Please come out to receive it.",
        ),
        CannedTemplate(
            "RIDER_AT_GATE", "RIDER", "RECIPIENT",
            "Project Delivery: your rider is at the gate with package "
            "{reference}. Please come to the gate.",
        ),
        CannedTemplate(
            "RIDER_ARRIVING_SOON", "RIDER", "RECIPIENT",
            "Project Delivery: your rider is arriving soon with package "
            "{reference}. Please keep your delivery PIN ready.",
        ),
        CannedTemplate(
            "RIDER_DELAYED", "RIDER", "RECIPIENT",
            "Project Delivery: your rider is delayed in traffic with "
            "package {reference} and is still on the way.",
        ),
        CannedTemplate(
            "RIDER_NEED_DIRECTIONS", "RIDER", "RECIPIENT",
            "Project Delivery: your rider is nearby with package "
            "{reference} but cannot find the exact spot. Please come to "
            "a visible landmark near your address.",
        ),
        CannedTemplate(
            "RIDER_DELAYED_TO_SENDER", "RIDER", "SENDER",
            "Project Delivery: your rider is delayed in traffic with "
            "package {reference} and is still on the way.",
        ),
        CannedTemplate(
            "SENDER_PACKAGE_SENT", "SENDER", "RECIPIENT",
            "Project Delivery: your package {reference} is on its way. "
            "Please keep your delivery PIN ready for the rider.",
        ),
        CannedTemplate(
            "SENDER_KEEP_PIN_READY", "SENDER", "RECIPIENT",
            "Project Delivery: a reminder to keep your delivery PIN "
            "ready for package {reference}. Give it to the rider only "
            "when you receive your package.",
        ),
    )
}


class CommsError(Exception):
    code = "COMMS_ERROR"
    status_code = 422


class CommsNotFound(CommsError):
    code = "NOT_FOUND"
    status_code = 404


class CannedCooldown(CommsError):
    code = "CANNED_MESSAGE_COOLDOWN"
    status_code = 409


class SmsNotConfigured(CommsError):
    code = "SMS_NOT_CONFIGURED"
    status_code = 503


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def _load(db: Session, task_id: UUID) -> tuple[DeliveryTask, CourierOrder, CourierQuote]:
    task = db.get(DeliveryTask, task_id)
    if task is None or task.source_type != "COURIER" or task.source_id is None:
        raise CommsNotFound("Delivery not found")
    order = db.get(CourierOrder, task.source_id)
    if order is None:
        raise CommsNotFound("Delivery not found")
    return task, order, db.get(CourierQuote, order.quote_id)


def caller_role(
    db: Session, *, task_id: UUID, user: User
) -> tuple[str, DeliveryTask, CourierOrder, CourierQuote]:
    """Resolve the caller as SENDER (owner) or RIDER (assigned), else 404.

    Non-participants get the same 404 as a missing delivery, matching
    the owner-scoped pattern elsewhere; no existence leak.
    """
    task, order, quote = _load(db, task_id)
    if order.customer_user_id == user.id:
        return "SENDER", task, order, quote
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user.id))
    if rider is not None and task.assigned_rider_id == rider.id:
        return "RIDER", task, order, quote
    raise CommsNotFound("Delivery not found")


def templates_for(role: str) -> list[CannedTemplate]:
    return [t for t in CANNED_TEMPLATES.values() if t.sender_role == role]


def send_canned_message(
    db: Session,
    *,
    task_id: UUID,
    user: User,
    template_key: str,
    sms_encryption_key: str | None,
    cooldown_seconds: int = CANNED_COOLDOWN_SECONDS,
    now: datetime | None = None,
) -> CannedMessageLog:
    now = now or datetime.now(UTC)
    role, task, order, quote = caller_role(db, task_id=task_id, user=user)
    template = CANNED_TEMPLATES.get(template_key)
    if template is None or template.sender_role != role:
        raise CommsError(f"Unknown canned template for {role}: {template_key}")
    if DeliveryStatus(task.status) in TERMINAL_STATUSES:
        raise CommsError("This delivery is finished; canned messages are closed")
    if not sms_encryption_key:
        raise SmsNotConfigured("SMS sending is not configured")
    recent = db.scalar(
        select(CannedMessageLog)
        .where(
            CannedMessageLog.task_id == task.id,
            CannedMessageLog.template_key == template_key,
        )
        .order_by(CannedMessageLog.created_at.desc())
        .limit(1)
    )
    if recent is not None and now - _aware(recent.created_at) < timedelta(
        seconds=cooldown_seconds
    ):
        raise CannedCooldown(
            f"This message was just sent; wait {cooldown_seconds} seconds"
        )
    recipient_phone = (
        quote.recipient_phone_e164
        if template.recipient_role == "RECIPIENT"
        else quote.sender_phone_e164
    )
    notification_id = enqueue_sms(
        db,
        recipient=recipient_phone,
        message=template.text.format(reference=order.reference),
        encryption_key=sms_encryption_key,
        now=now,
    )
    log = CannedMessageLog(
        id=uuid4(),
        task_id=task.id,
        order_id=order.id,
        sender_user_id=user.id,
        sender_role=role,
        recipient_role=template.recipient_role,
        template_key=template_key,
        notification_id=notification_id,
        created_at=now,
    )
    db.add(log)
    db.flush()
    return log


def rate_delivery(
    db: Session,
    *,
    task_id: UUID,
    user: User,
    stars: int,
    comment: str | None = None,
    now: datetime | None = None,
) -> DeliveryRating:
    """The sender's one rating, after DELIVERED only.

    Idempotent create-or-update: rating again updates stars/comment on
    the same row, so there is never more than one rating per delivery.
    """
    now = now or datetime.now(UTC)
    role, task, order, _quote = caller_role(db, task_id=task_id, user=user)
    if role != "SENDER":
        raise CommsError("Only the sender can rate a delivery")
    if task.status != DeliveryStatus.DELIVERED.value:
        raise CommsError("A delivery can be rated once it is delivered")
    if not 1 <= stars <= 5:
        raise CommsError("Stars must be between 1 and 5")
    cleaned = comment.strip() if comment and comment.strip() else None
    existing = db.scalar(
        select(DeliveryRating).where(DeliveryRating.task_id == task.id)
    )
    if existing is not None:
        if existing.sender_user_id != user.id:
            raise CommsError("Only the sender can rate a delivery")
        existing.stars = stars
        existing.comment = cleaned
        db.flush()
        return existing
    rating = DeliveryRating(
        id=uuid4(),
        task_id=task.id,
        order_id=order.id,
        rider_id=task.assigned_rider_id,
        sender_user_id=user.id,
        stars=stars,
        comment=cleaned,
        created_at=now,
    )
    db.add(rating)
    db.flush()
    return rating


def get_own_rating(
    db: Session, *, task_id: UUID, user: User
) -> DeliveryRating | None:
    """The sender's rating for a delivery, or None if not yet rated."""
    role, task, _order, _quote = caller_role(db, task_id=task_id, user=user)
    if role != "SENDER":
        raise CommsError("Only the sender can rate a delivery")
    return db.scalar(
        select(DeliveryRating).where(
            DeliveryRating.task_id == task.id,
            DeliveryRating.sender_user_id == user.id,
        )
    )


def rider_rating_aggregate(
    db: Session, rider_id: UUID | None
) -> tuple[float | None, int]:
    """(average stars rounded to 2dp, rating count) for a rider.

    Average is None when the rider has no ratings yet — never invent
    a score. Ratings snapshot the rider at delivery time, so this is
    the rider who actually carried each rated parcel.
    """
    if rider_id is None:
        return None, 0
    average, count = db.execute(
        select(func.avg(DeliveryRating.stars), func.count(DeliveryRating.id))
        .where(DeliveryRating.rider_id == rider_id)
    ).one()
    count = int(count or 0)
    if not count or average is None:
        return None, 0
    return round(float(average), 2), count
