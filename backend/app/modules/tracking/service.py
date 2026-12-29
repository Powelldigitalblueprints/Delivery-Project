"""Tracking share links, views and SMS matrix completion (slice 6).

Design §4: recipient share link (signed/expiring/read-only, no
account) + sender tracking view + realtime updates; SMS matrix —
recipient booked/PIN (slice 3), rider assigned (here), arriving and
delivered (slice 5); sender assigned (here), picked up, delivered /
returned, unable-to-deliver (slice 5). Reassignment and no-rider
expiry also notify the sender here (design §3).

Realtime transport: WebSocket handlers poll the database on a short
interval (config, default 5 s, matching the design's location
throttle) instead of Redis pub/sub. That mirrors slice 4's DB-driven
dispatch sweep (no Redis in v1) and keeps a single source of truth;
Redis fan-out can replace the poll loop without changing the wire
format when instance count justifies it. A plain GET polling fallback
serves the identical payload.

ETA is an estimate, labelled by source: OSRM routed duration when
routing is enabled (D8, app.modules.routing) and a route is
available, otherwise straight-line distance from the rider's last
reported position to the current target, times the configured road
factor, at a configured average speed (STRAIGHT_LINE_ESTIMATE). No
ETA is served from a stale position — a wrong ETA is worse than none.
"""

import hashlib
import math
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.state_machine import (
    ACTIVE_ASSIGNMENT_STATUSES,
    TERMINAL_STATUSES,
    DeliveryStatus,
)
from app.modules.dispatch.models import RiderAvailability
from app.modules.identity.models import User
from app.modules.identity.notifications import enqueue_sms
from app.modules.jobs.comms import rider_rating_aggregate
from app.modules.jobs.models import ContactReveal
from app.modules.riders.models import RiderDocument, RiderProfile, RiderVehicle
from app.modules.routing import (
    SOURCE_OSRM_ROAD,
    SOURCE_STRAIGHT_LINE,
    RouteProvider,
    route_provider_from_settings,
)
from app.modules.storage import StorageError, StorageProvider
from app.modules.tracking.models import TrackingShareLink
from app.modules.tracking.schemas import (
    RecipientTrackingResponse,
    RiderContactResponse,
    SenderTrackingResponse,
    TrackingPoint,
    TrackingPosition,
    TrackingRider,
    TrackingTimelineEvent,
)


@dataclass(frozen=True)
class TrackingConfig:
    share_link_ttl_hours: int = 72
    location_stale_seconds: int = 120
    eta_speed_kmh: float = 25.0
    road_factor: float = 1.3
    ws_poll_seconds: float = 5.0
    share_base_url: str | None = None
    # Shared OSRM provider when ROUTING_PROVIDER=osrm, else None
    # (labelled straight-line ETA). Tests inject a fake here.
    route_provider: RouteProvider | None = None

    @classmethod
    def from_settings(cls, settings) -> "TrackingConfig":
        return cls(
            share_link_ttl_hours=settings.tracking_share_link_ttl_hours,
            location_stale_seconds=settings.tracking_location_stale_seconds,
            eta_speed_kmh=settings.tracking_eta_speed_kmh,
            road_factor=settings.courier_road_factor,
            ws_poll_seconds=settings.tracking_ws_poll_seconds,
            share_base_url=settings.tracking_share_base_url,
            route_provider=route_provider_from_settings(settings),
        )


class TrackingError(Exception):
    code = "TRACKING_ERROR"
    status_code = 422


class TrackingNotFound(TrackingError):
    """Generic 404: unknown, expired and revoked links look identical."""

    code = "TRACKING_LINK_NOT_FOUND"
    status_code = 404


class RiderContactNotAvailable(TrackingError):
    """D7: no rider phone before assignment or after a terminal state."""

    code = "RIDER_CONTACT_NOT_AVAILABLE"
    status_code = 409


@dataclass
class TrackingContext:
    task: DeliveryTask
    order: CourierOrder
    quote: CourierQuote


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tracking_url(config: TrackingConfig, token: str) -> str | None:
    """Public recipient link for SMS / sender UI.

    This is the FRONTEND route ``/t/{token}`` (frontend/src/App.tsx),
    not the API polling route ``GET /api/v1/track/{token}`` the page
    itself calls. Building ``/track/{token}`` here sent recipients to
    a frontend path that does not exist.
    """
    if not config.share_base_url:
        return None
    return f"{config.share_base_url.rstrip('/')}/t/{token}"


def _load_context(db: Session, task: DeliveryTask) -> TrackingContext:
    if task.source_type != "COURIER" or task.source_id is None:
        raise TrackingNotFound("Tracking not found")
    order = db.get(CourierOrder, task.source_id)
    if order is None:
        raise TrackingNotFound("Tracking not found")
    quote = db.get(CourierQuote, order.quote_id)
    if quote is None:
        raise TrackingNotFound("Tracking not found")
    return TrackingContext(task=task, order=order, quote=quote)


def _owned_order_context(
    db: Session, *, order_id: UUID, sender: User
) -> TrackingContext:
    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id,
            CourierOrder.customer_user_id == sender.id,
        )
    )
    if order is None:
        raise TrackingNotFound("Order not found")
    task = db.get(DeliveryTask, order.delivery_task_id)
    if task is None:
        raise TrackingNotFound("Order not found")
    return TrackingContext(
        task=task, order=order, quote=db.get(CourierQuote, order.quote_id)
    )


# --- Share link lifecycle -------------------------------------------------


def create_share_link(
    db: Session,
    *,
    task: DeliveryTask,
    order: CourierOrder,
    created_by_user_id: UUID | None,
    config: TrackingConfig,
    now: datetime | None = None,
) -> tuple[TrackingShareLink, str]:
    """Create (or rotate) the task's recipient link; plain token once.

    Any existing unrevoked link is revoked in the same transaction, so
    the old token stops working the moment the new one exists.
    """
    now = now or datetime.now(UTC)
    db.execute(
        update(TrackingShareLink)
        .where(
            TrackingShareLink.task_id == task.id,
            TrackingShareLink.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token = secrets.token_urlsafe(32)
    link = TrackingShareLink(
        id=uuid4(),
        task_id=task.id,
        order_id=order.id,
        audience="RECIPIENT",
        token_hash=hash_token(token),
        created_by_user_id=created_by_user_id,
        created_at=now,
        expires_at=now + timedelta(hours=config.share_link_ttl_hours),
        access_count=0,
    )
    db.add(link)
    db.flush()
    return link, token


def rotate_share_link_for_sender(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    config: TrackingConfig,
    now: datetime | None = None,
) -> tuple[TrackingShareLink, str, TrackingContext]:
    ctx = _owned_order_context(db, order_id=order_id, sender=sender)
    link, token = create_share_link(
        db,
        task=ctx.task,
        order=ctx.order,
        created_by_user_id=sender.id,
        config=config,
        now=now,
    )
    return link, token, ctx


def revoke_share_link_for_sender(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    now: datetime | None = None,
) -> bool:
    """Revoke the live link; True when one was actually revoked."""
    now = now or datetime.now(UTC)
    ctx = _owned_order_context(db, order_id=order_id, sender=sender)
    result = db.execute(
        update(TrackingShareLink)
        .where(
            TrackingShareLink.task_id == ctx.task.id,
            TrackingShareLink.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    db.flush()
    return result.rowcount > 0


def live_share_link(db: Session, task_id: UUID) -> TrackingShareLink | None:
    return db.scalar(
        select(TrackingShareLink).where(
            TrackingShareLink.task_id == task_id,
            TrackingShareLink.revoked_at.is_(None),
        )
    )


def resolve_share_token(
    db: Session, token: str, *, now: datetime | None = None, record_access: bool = True
) -> tuple[TrackingShareLink, TrackingContext]:
    """Resolve a plain token or raise the generic 404.

    Unknown, expired and revoked tokens are indistinguishable to the
    caller, so the endpoint is not an oracle for guessing links.
    """
    now = now or datetime.now(UTC)
    if not token or len(token) > 200:
        raise TrackingNotFound("Tracking link not found")
    link = db.scalar(
        select(TrackingShareLink).where(
            TrackingShareLink.token_hash == hash_token(token)
        )
    )
    if (
        link is None
        or link.revoked_at is not None
        or _aware(link.expires_at) <= now
    ):
        raise TrackingNotFound("Tracking link not found")
    task = db.get(DeliveryTask, link.task_id)
    if task is None:
        raise TrackingNotFound("Tracking link not found")
    if record_access:
        link.access_count += 1
        link.last_accessed_at = now
        db.flush()
    return link, _load_context(db, task)


# --- Tracking views ---------------------------------------------------------

_ETA_TARGETS: dict[DeliveryStatus, tuple[str, str]] = {
    # status -> (eta_target label, which snapshot the rider heads to)
    DeliveryStatus.ASSIGNED: ("PICKUP", "pickup"),
    DeliveryStatus.ARRIVING_PICKUP: ("PICKUP", "pickup"),
    DeliveryStatus.PICKED_UP: ("DROPOFF", "dropoff"),
    DeliveryStatus.EN_ROUTE: ("DROPOFF", "dropoff"),
    DeliveryStatus.ARRIVING_DROPOFF: ("DROPOFF", "dropoff"),
    DeliveryStatus.UNABLE_TO_DELIVER: ("DROPOFF", "dropoff"),
    DeliveryStatus.RETURNING: ("RETURN_PICKUP", "pickup"),
}


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(min(1.0, math.sqrt(haversine)))


def _rider_photo(
    db: Session, rider: RiderProfile, storage: StorageProvider | None
) -> tuple[str | None, datetime | None]:
    """Approved PROFILE_PHOTO as a short-lived presigned URL, or None.

    Only an APPROVED image document is ever shown (a pending/rejected
    upload or a PDF parked under PROFILE_PHOTO stays private), and a
    storage failure degrades to the initial avatar instead of breaking
    tracking. The storage key itself is never returned.
    """
    if storage is None:
        return None, None
    document = db.scalar(
        select(RiderDocument)
        .where(
            RiderDocument.rider_id == rider.id,
            RiderDocument.document_type == "PROFILE_PHOTO",
            RiderDocument.status == "APPROVED",
            RiderDocument.mime_type.in_(
                ("image/jpeg", "image/png", "image/webp")
            ),
        )
        .order_by(RiderDocument.created_at.desc())
        .limit(1)
    )
    if document is None:
        return None, None
    try:
        presigned = storage.presign_download(storage_key=document.storage_key)
    except StorageError:
        return None, None
    return presigned.download_url, presigned.expires_at


def _rider_view(
    db: Session,
    task: DeliveryTask,
    storage: StorageProvider | None = None,
) -> TrackingRider | None:
    status = DeliveryStatus(task.status)
    if task.assigned_rider_id is None or status not in ACTIVE_ASSIGNMENT_STATUSES:
        return None
    rider = db.get(RiderProfile, task.assigned_rider_id)
    if rider is None:
        return None
    vehicle = db.scalar(
        select(RiderVehicle)
        .where(RiderVehicle.rider_id == rider.id)
        .order_by(RiderVehicle.is_active.desc(), RiderVehicle.updated_at.desc())
        .limit(1)
    )
    average, count = rider_rating_aggregate(db, rider.id)
    photo_url, photo_url_expires_at = _rider_photo(db, rider, storage)
    return TrackingRider(
        first_name=rider.first_name,
        vehicle_type=vehicle.vehicle_type if vehicle else None,
        vehicle_colour=vehicle.colour if vehicle else None,
        vehicle_registration=vehicle.registration_number if vehicle else None,
        rating_average=average,
        rating_count=count,
        photo_url=photo_url,
        photo_url_expires_at=photo_url_expires_at,
    )


def _position_view(
    db: Session, task: DeliveryTask, config: TrackingConfig, now: datetime
) -> TrackingPosition | None:
    """Live position only while a rider is actively on the delivery."""
    status = DeliveryStatus(task.status)
    if task.assigned_rider_id is None or status not in ACTIVE_ASSIGNMENT_STATUSES:
        return None
    availability = db.get(RiderAvailability, task.assigned_rider_id)
    if (
        availability is None
        or availability.last_latitude is None
        or availability.last_longitude is None
        or availability.last_location_at is None
    ):
        return None
    recorded_at = _aware(availability.last_location_at)
    age_seconds = max(0, int((now - recorded_at).total_seconds()))
    return TrackingPosition(
        latitude=float(availability.last_latitude),
        longitude=float(availability.last_longitude),
        accuracy_m=availability.last_accuracy_m,
        recorded_at=recorded_at,
        age_seconds=age_seconds,
        is_stale=age_seconds > config.location_stale_seconds,
    )


def _eta(
    ctx: TrackingContext,
    position: TrackingPosition | None,
    config: TrackingConfig,
) -> tuple[int | None, str | None, str | None, int | None]:
    """(eta_minutes, eta_target, eta_source, eta_distance_m)."""
    status = DeliveryStatus(ctx.task.status)
    target = _ETA_TARGETS.get(status)
    if target is None or position is None or position.is_stale:
        return None, target[0] if target else None, None, None
    label, which = target
    if which == "pickup":
        target_lat = float(ctx.quote.pickup_latitude)
        target_lng = float(ctx.quote.pickup_longitude)
    else:
        target_lat = float(ctx.quote.dropoff_latitude)
        target_lng = float(ctx.quote.dropoff_longitude)
    if config.route_provider is not None:
        routed = config.route_provider.route(
            from_latitude=position.latitude,
            from_longitude=position.longitude,
            to_latitude=target_lat,
            to_longitude=target_lng,
        )
        if routed is not None:
            return (
                max(1, math.ceil(routed.duration_seconds / 60)),
                label,
                SOURCE_OSRM_ROAD,
                routed.distance_m,
            )
        # Routing unavailable/pacing spent: labelled fallback below.
    road_m = (
        _haversine_m(position.latitude, position.longitude, target_lat, target_lng)
        * config.road_factor
    )
    speed_m_per_min = config.eta_speed_kmh * 1000 / 60
    if speed_m_per_min <= 0:
        return None, label, None, None
    return (
        max(1, math.ceil(road_m / speed_m_per_min)),
        label,
        SOURCE_STRAIGHT_LINE,
        round(road_m),
    )


def _timeline(db: Session, task: DeliveryTask) -> list[TrackingTimelineEvent]:
    events = db.scalars(
        select(DeliveryEvent)
        .where(DeliveryEvent.task_id == task.id)
        .order_by(DeliveryEvent.seq.asc())
    ).all()
    timeline: list[TrackingTimelineEvent] = []
    for event in events:
        if event.to_status == DeliveryStatus.DRAFT_QUOTE.value:
            continue
        if timeline and timeline[-1].status == event.to_status:
            continue
        timeline.append(
            TrackingTimelineEvent(status=event.to_status, at=_aware(event.created_at))
        )
    return timeline


def recipient_tracking(
    db: Session,
    ctx: TrackingContext,
    *,
    config: TrackingConfig,
    now: datetime | None = None,
    storage: StorageProvider | None = None,
) -> RecipientTrackingResponse:
    now = now or datetime.now(UTC)
    status = DeliveryStatus(ctx.task.status)
    position = _position_view(db, ctx.task, config, now)
    eta_minutes, eta_target, eta_source, eta_distance_m = _eta(ctx, position, config)
    return RecipientTrackingResponse(
        task_id=ctx.task.id,
        pickup=TrackingPoint(
            latitude=float(ctx.quote.pickup_latitude),
            longitude=float(ctx.quote.pickup_longitude),
        ),
        dropoff=TrackingPoint(
            latitude=float(ctx.quote.dropoff_latitude),
            longitude=float(ctx.quote.dropoff_longitude),
        ),
        reference=ctx.order.reference,
        status=status.value,
        is_terminal=status in TERMINAL_STATUSES,
        dropoff_area=ctx.quote.dropoff_area,
        dropoff_city=ctx.quote.dropoff_city,
        rider=_rider_view(db, ctx.task, storage),
        position=position,
        eta_minutes=eta_minutes,
        eta_target=eta_target,
        eta_source=eta_source,
        eta_distance_m=eta_distance_m,
        timeline=_timeline(db, ctx.task),
        delivered_at=_aware(ctx.task.delivered_at),
        updated_at=_aware(ctx.task.updated_at),
    )


def sender_tracking(
    db: Session,
    ctx: TrackingContext,
    *,
    config: TrackingConfig,
    now: datetime | None = None,
    storage: StorageProvider | None = None,
) -> SenderTrackingResponse:
    base = recipient_tracking(db, ctx, config=config, now=now, storage=storage)
    link = live_share_link(db, ctx.task.id)
    return SenderTrackingResponse(
        **base.model_dump(),
        order_id=ctx.order.id,
        pickup_area=ctx.quote.pickup_area,
        pickup_city=ctx.quote.pickup_city,
        proof_type=ctx.task.proof_type,
        share_link_expires_at=_aware(link.expires_at) if link else None,
    )


def sender_tracking_for_order(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    config: TrackingConfig,
    now: datetime | None = None,
    storage: StorageProvider | None = None,
) -> SenderTrackingResponse:
    ctx = _owned_order_context(db, order_id=order_id, sender=sender)
    return sender_tracking(db, ctx, config=config, now=now, storage=storage)


def tracking_for_task_viewer(
    db: Session,
    *,
    task_id: UUID,
    viewer: User,
    config: TrackingConfig,
    now: datetime | None = None,
    storage: StorageProvider | None = None,
) -> SenderTrackingResponse:
    """Authenticated task tracking: sender or assigned rider only."""
    task = db.get(DeliveryTask, task_id)
    if task is None:
        raise TrackingNotFound("Tracking not found")
    ctx = _load_context(db, task)
    if ctx.order.customer_user_id == viewer.id:
        return sender_tracking(db, ctx, config=config, now=now, storage=storage)
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == viewer.id))
    if rider is not None and task.assigned_rider_id == rider.id:
        return sender_tracking(db, ctx, config=config, now=now, storage=storage)
    raise TrackingNotFound("Tracking not found")


def reveal_rider_contact(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    now: datetime | None = None,
) -> RiderContactResponse:
    """D7 rider-card call reveal: sender only, after assignment, logged.

    The number is never in any tracking payload. This is the one
    sender-side reveal path: order ownership is required (non-owners
    get the generic 404), the rider must be actively assigned (before
    assignment and after a terminal state the number hides again,
    409), and a ContactReveal audit row is written in the caller's
    transaction — the endpoint commits before responding, so a number
    is never returned without its log row. The anonymous recipient
    share link gets no reveal: there is no viewer to log.
    """
    ctx = _owned_order_context(db, order_id=order_id, sender=sender)
    status = DeliveryStatus(ctx.task.status)
    if (
        ctx.task.assigned_rider_id is None
        or status not in ACTIVE_ASSIGNMENT_STATUSES
    ):
        raise RiderContactNotAvailable(
            "Your rider's number is available once a rider is assigned "
            "and until the delivery ends."
        )
    rider = db.get(RiderProfile, ctx.task.assigned_rider_id)
    rider_user = db.get(User, rider.user_id) if rider is not None else None
    if rider is None or rider_user is None:
        raise RiderContactNotAvailable(
            "Your rider's number is not available for this delivery."
        )
    revealed_at = now or datetime.now(UTC)
    db.add(
        ContactReveal(
            id=uuid4(),
            task_id=ctx.task.id,
            order_id=ctx.order.id,
            viewer_user_id=sender.id,
            viewer_role="SENDER",
            revealed_fields="rider_phone",
            created_at=revealed_at,
        )
    )
    db.flush()
    return RiderContactResponse(
        order_id=ctx.order.id,
        task_id=ctx.task.id,
        rider_first_name=rider.first_name,
        phone_e164=rider_user.phone_e164,
        revealed_at=revealed_at,
    )


# --- SMS matrix completion (design §4) -------------------------------------


def _sms(
    db: Session,
    *,
    to: str,
    message: str,
    encryption_key: str | None,
    now: datetime,
) -> None:
    """Same-transaction outbox enqueue, like slices 3 and 5."""
    if encryption_key:
        enqueue_sms(db, recipient=to, message=message, encryption_key=encryption_key, now=now)


def notify_rider_assigned(
    db: Session,
    *,
    task: DeliveryTask,
    rider: RiderProfile,
    sms_encryption_key: str | None,
    now: datetime | None = None,
) -> None:
    """Sender + recipient 'rider assigned' SMS (design §4 matrix)."""
    if not sms_encryption_key:
        return
    now = now or datetime.now(UTC)
    try:
        ctx = _load_context(db, task)
    except TrackingNotFound:
        return
    vehicle = db.scalar(
        select(RiderVehicle)
        .where(RiderVehicle.rider_id == rider.id, RiderVehicle.is_active.is_(True))
        .order_by(RiderVehicle.updated_at.desc())
        .limit(1)
    )
    plate = f" ({vehicle.registration_number})" if vehicle else ""
    _sms(
        db,
        to=ctx.quote.sender_phone_e164,
        message=(
            f"Project Delivery: rider {rider.first_name}{plate} has been "
            f"assigned to package {ctx.order.reference} and is heading to pickup."
        ),
        encryption_key=sms_encryption_key,
        now=now,
    )
    if ctx.quote.recipient_phone_e164 != ctx.quote.sender_phone_e164:
        _sms(
            db,
            to=ctx.quote.recipient_phone_e164,
            message=(
                f"Project Delivery: rider {rider.first_name}{plate} is bringing "
                f"package {ctx.order.reference}. Please keep your delivery PIN ready."
            ),
            encryption_key=sms_encryption_key,
            now=now,
        )


def notify_reassignment(
    db: Session,
    *,
    task: DeliveryTask,
    sms_encryption_key: str | None,
    now: datetime | None = None,
) -> None:
    """Sender SMS when a rider releases pre-pickup (design §3)."""
    if not sms_encryption_key:
        return
    now = now or datetime.now(UTC)
    try:
        ctx = _load_context(db, task)
    except TrackingNotFound:
        return
    _sms(
        db,
        to=ctx.quote.sender_phone_e164,
        message=(
            f"Project Delivery: we are assigning another rider to package "
            f"{ctx.order.reference}. No extra charge."
        ),
        encryption_key=sms_encryption_key,
        now=now,
    )


def notify_no_rider(
    db: Session,
    *,
    task: DeliveryTask,
    sms_encryption_key: str | None,
    now: datetime | None = None,
) -> None:
    """Sender SMS when the search expires with no rider (design §2)."""
    if not sms_encryption_key:
        return
    now = now or datetime.now(UTC)
    try:
        ctx = _load_context(db, task)
    except TrackingNotFound:
        return
    _sms(
        db,
        to=ctx.quote.sender_phone_e164,
        message=(
            f"Project Delivery: we could not find a rider for package "
            f"{ctx.order.reference}. Please book again shortly."
        ),
        encryption_key=sms_encryption_key,
        now=now,
    )
