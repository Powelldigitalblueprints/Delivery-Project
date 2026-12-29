"""Dispatch service: eligibility, sequential offers, accept/decline (slice 4).

Decision D5 (Abdul, 2026-12-23): sequential offers (one rider at a time),
25-second offer expiry, search rings widening 2/4/7 km, 10-minute
no-rider expiry — all config (``DispatchConfig`` from settings). Rings
widen by availability: the offer goes to the best eligible rider in the
smallest ring that has one, so a customer never waits out a ring timer
when nobody is inside it. Ranking is nearest-first with a fairness
tie-break (longest idle first among near-equal distances).

Candidate search uses PostGIS ``ST_DWithin``/``ST_Distance`` on
PostgreSQL and haversine in Python elsewhere (SQLite unit tests); the
eligibility filters are identical SQL in both paths.

The sweep is DB-driven (no Redis in v1, flagged in the PR): a worker
polls ``sweep`` like the notification outbox worker. Callers own the
transaction — this module flushes but never commits. Errors that must
persist their side effects (expiring an offer and cascading to the next
rider before answering 409) carry ``persist_changes = True``; the API
layer commits before returning those errors.

Slice 7 adds COD-cash gating (Decision D9 settled 2026-12-23 (recommended package) caps):
riders at/over their cash cap, with overdue remittance, or on probation
above their per-order limit are not offered COD-cash tasks (non-COD work
keeps flowing), prepaid tasks are never offered before capture, and a
prepaid no-rider expiry auto-refunds escrow. No surge (D6, config 1.0).
Document-expiry and vehicle-capacity matching
are not eligibility gates yet — approval (slice 1) is the document gate,
and vehicles carry no capacity fields (design §10).
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.courier.models import CourierOrder
from app.modules.deliveries.models import DeliveryTask
from app.modules.deliveries.service import (
    DeliveryError,
    transition,
)
from app.modules.deliveries.state_machine import (
    ACTIVE_ASSIGNMENT_STATUSES,
    ActorType,
    DeliveryStatus,
)
from app.modules.dispatch.models import DispatchOffer, RiderAvailability, RiderLocation
from app.modules.money.config import MoneyConfig
from app.modules.money.service import (
    auto_refund_escrow_remainder,
    rider_cod_state,
)
from app.modules.push.service import notify_rider_offer, notify_sender_assigned
from app.modules.riders.models import RiderProfile, RiderVehicle
from app.modules.tracking.service import (
    notify_no_rider,
    notify_reassignment,
    notify_rider_assigned,
)

# Distances within this bucket count as near-equal for the idle tie-break.
_FAIRNESS_BUCKET_M = 250
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class DispatchConfig:
    offer_expiry_seconds: int = 25
    ring_radii_m: tuple[int, ...] = (2000, 4000, 7000)
    search_timeout_seconds: int = 600
    location_freshness_seconds: int = 60
    location_history_throttle_seconds: int = 30
    sweep_batch_size: int = 100
    reoffer_cooldown_seconds: int = 60
    # Web Push enqueue gate: False (VAPID unset) = no outbox rows and
    # no push-table access at all, so existing flows/tests are untouched.
    web_push_enabled: bool = False
    # FCM enqueue gate: False (FCM env unset) = no FCM outbox rows.
    fcm_enabled: bool = False
    # Slice 7 money/COD gating config (decision D9 (settled 2026-12-23) defaults).
    money: MoneyConfig = field(default_factory=MoneyConfig)

    @classmethod
    def from_settings(cls, settings: Settings) -> "DispatchConfig":
        return cls(
            offer_expiry_seconds=settings.dispatch_offer_expiry_seconds,
            ring_radii_m=tuple(sorted(settings.dispatch_ring_radii_m)),
            search_timeout_seconds=settings.dispatch_search_timeout_seconds,
            location_freshness_seconds=settings.dispatch_location_freshness_seconds,
            location_history_throttle_seconds=(
                settings.dispatch_location_history_throttle_seconds
            ),
            sweep_batch_size=settings.dispatch_sweep_batch_size,
            reoffer_cooldown_seconds=settings.dispatch_reoffer_cooldown_seconds,
            web_push_enabled=settings.web_push_enabled,
            fcm_enabled=settings.fcm_enabled,
            money=MoneyConfig.from_settings(settings),
        )


class DispatchError(Exception):
    """Base error with a stable machine code for the API layer (design §6)."""

    code = "DISPATCH_ERROR"
    status_code = 422
    # True when the error path deliberately changed state (offer expiry /
    # cancellation + cascade) that must be committed before responding.
    persist_changes = False


class OfferNotFound(DispatchError):
    code = "OFFER_NOT_FOUND"
    status_code = 404


class OfferExpired(DispatchError):
    code = "OFFER_EXPIRED"
    status_code = 409
    persist_changes = True


class OfferTaken(DispatchError):
    """The task was claimed or the rider already holds an active delivery."""

    code = "OFFER_TAKEN"
    status_code = 409
    persist_changes = True


class OfferNotLive(DispatchError):
    code = "OFFER_NOT_LIVE"
    status_code = 409


class RiderNotEligible(DispatchError):
    code = "RIDER_NOT_ELIGIBLE"
    status_code = 409


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return round(2 * 6_371_000 * math.asin(min(1.0, math.sqrt(haversine))))


def _mirror_order_status(db: Session, task: DeliveryTask) -> None:
    """Keep the courier order's status mirror in step with the task."""
    db.execute(
        update(CourierOrder)
        .where(CourierOrder.delivery_task_id == task.id)
        .values(status=task.status)
    )


def _availability(db: Session, rider_id: UUID) -> RiderAvailability | None:
    return db.get(RiderAvailability, rider_id)


def _get_or_create_availability(
    db: Session, rider_id: UUID, now: datetime
) -> RiderAvailability:
    availability = _availability(db, rider_id)
    if availability is None:
        availability = RiderAvailability(
            rider_id=rider_id, is_online=False, created_at=now, updated_at=now
        )
        db.add(availability)
        db.flush()
    return availability


def _has_active_delivery(db: Session, rider_id: UUID) -> bool:
    return bool(
        db.scalar(
            select(
                exists().where(
                    DeliveryTask.assigned_rider_id == rider_id,
                    DeliveryTask.status.in_(
                        [status.value for status in ACTIVE_ASSIGNMENT_STATUSES]
                    ),
                )
            )
        )
    )


def offer_searching_tasks(
    db: Session, *, config: DispatchConfig, now: datetime | None = None
) -> int:
    """Offer SEARCHING tasks now instead of waiting for the sweep.

    Called on courier confirm (endpoint), rider going online and rider
    location posts, so a fresh rider/order pair matches immediately.
    ``ensure_offer`` is idempotent (live-offer check + one-live-offer
    unique index), so racing the sweep is safe. Returns offers made.
    """
    now = now or datetime.now(UTC)
    tasks = db.scalars(
        select(DeliveryTask)
        .where(DeliveryTask.status == DeliveryStatus.SEARCHING.value)
        .order_by(
            DeliveryTask.searching_started_at.asc(), DeliveryTask.created_at.asc()
        )
        .limit(config.sweep_batch_size)
    ).all()
    made = 0
    for task in tasks:
        # A dispatch hiccup must never break the rider heartbeat /
        # availability call that triggered this; the sweep retries.
        try:
            with db.begin_nested():
                if ensure_offer(db, task, config=config, now=now) is not None:
                    made += 1
        except Exception:  # noqa: BLE001 - sweep is the backstop
            continue
    return made


def set_availability(
    db: Session,
    *,
    rider: RiderProfile,
    is_online: bool,
    config: DispatchConfig,
    now: datetime | None = None,
) -> RiderAvailability:
    """Toggle a rider online/offline.

    Going offline cancels any live offer the rider holds and cascades
    that task to the next candidate immediately.
    """
    now = now or datetime.now(UTC)
    availability = _get_or_create_availability(db, rider.id, now)
    if is_online and not availability.is_online:
        availability.online_since = now
        if not _has_active_delivery(db, rider.id):
            availability.idle_since = now
    elif not is_online and availability.is_online:
        availability.online_since = None
        availability.idle_since = None
    availability.is_online = is_online
    availability.updated_at = now
    db.flush()

    if not is_online:
        live = db.scalar(
            select(DispatchOffer).where(
                DispatchOffer.rider_id == rider.id,
                DispatchOffer.status == "OFFERED",
            )
        )
        if live is not None:
            live.status = "CANCELLED"
            live.responded_at = now
            live.decline_reason = "Rider went offline"
            live.updated_at = now
            db.flush()
            task = db.get(DeliveryTask, live.task_id)
            if task is not None:
                ensure_offer(db, task, config=config, now=now)
    elif is_online:
        # A rider coming online may match a waiting SEARCHING task.
        offer_searching_tasks(db, config=config, now=now)
    return availability


def record_location(
    db: Session,
    *,
    rider: RiderProfile,
    latitude: float,
    longitude: float,
    accuracy_m: int | None = None,
    config: DispatchConfig,
    now: datetime | None = None,
) -> RiderAvailability:
    """Store the rider's latest position; history rows are throttled."""
    now = now or datetime.now(UTC)
    availability = _get_or_create_availability(db, rider.id, now)
    availability.last_latitude = latitude
    availability.last_longitude = longitude
    availability.last_accuracy_m = accuracy_m
    availability.last_location_at = now
    availability.updated_at = now
    db.flush()

    last_history_at = _aware(
        db.scalar(
            select(func.max(RiderLocation.recorded_at)).where(
                RiderLocation.rider_id == rider.id
            )
        )
    )
    throttle = timedelta(seconds=config.location_history_throttle_seconds)
    if last_history_at is None or now - last_history_at >= throttle:
        db.add(
            RiderLocation(
                id=uuid4(),
                rider_id=rider.id,
                latitude=latitude,
                longitude=longitude,
                accuracy_m=accuracy_m,
                recorded_at=now,
                created_at=now,
            )
        )
        db.flush()
    if availability.is_online:
        # Fresh fix may make this rider eligible for a waiting task
        # (or eligible again for a re-offer after cooldown).
        offer_searching_tasks(db, config=config, now=now)
    return availability


@dataclass(frozen=True)
class Candidate:
    rider_id: UUID
    distance_m: int
    ring_m: int
    idle_since: datetime
    # True when this rider's earlier offer on the task expired unseen
    # and the re-offer cooldown has passed; fresh riders rank first.
    is_reoffer: bool = False


def _task_order(db: Session, task: DeliveryTask) -> CourierOrder | None:
    if task.source_type != "COURIER" or task.source_id is None:
        return None
    return db.get(CourierOrder, task.source_id)


def _cod_cash_blocked(
    db: Session,
    *,
    order: CourierOrder | None,
    rider: RiderProfile,
    config: DispatchConfig,
    now: datetime,
) -> bool:
    """True when D9 gating bars this rider from a COD-cash task."""
    if order is None or order.payment_method != "COD_CASH":
        return False
    state = rider_cod_state(db, rider=rider, config=config.money, now=now)
    eligible, _reason = state.eligible_for(order.cod_amount_pesewas)
    return not eligible


def _prior_offer_state(
    db: Session, task: DeliveryTask, *, config: DispatchConfig, now: datetime
) -> dict[UUID, str]:
    """Per-rider prior-offer verdict for this task.

    DECLINED / CANCELLED / ACCEPTED (released) -> excluded forever.
    EXPIRED -> REOFFERABLE once the cooldown since expiry has passed,
    COOLDOWN until then. Latest offer per rider wins.
    """
    offers = db.scalars(
        select(DispatchOffer)
        .where(DispatchOffer.task_id == task.id)
        .order_by(DispatchOffer.offered_at.asc())
    ).all()
    state: dict[UUID, str] = {}
    cooldown = timedelta(seconds=config.reoffer_cooldown_seconds)
    for offer in offers:
        if offer.status == "EXPIRED":
            expired_at = _aware(offer.responded_at) or _aware(offer.expires_at)
            state[offer.rider_id] = (
                "REOFFERABLE"
                if expired_at is not None and now - expired_at >= cooldown
                else "COOLDOWN"
            )
        elif offer.status in ("DECLINED", "CANCELLED", "ACCEPTED"):
            state[offer.rider_id] = offer.status
    return state


def _eligible_candidates(
    db: Session, task: DeliveryTask, *, config: DispatchConfig, now: datetime
) -> list[Candidate]:
    """Eligible riders for ``task``, best first (design §3).

    Eligible: APPROVED, online, location fresh, an active vehicle, no
    active delivery, and not already holding a live offer. Riders who
    declined (or cancelled/accepted-then-released) this task are never
    re-offered it; a rider whose offer merely EXPIRED unseen may be
    re-offered after ``reoffer_cooldown_seconds``, ranked behind every
    fresh candidate so re-offer only happens when nobody else is
    eligible.
    """
    if task.pickup_latitude is None or task.pickup_longitude is None:
        return []
    pickup_lat = float(task.pickup_latitude)
    pickup_lng = float(task.pickup_longitude)
    fresh_after = now - timedelta(seconds=config.location_freshness_seconds)
    max_ring_m = max(config.ring_radii_m)

    prior = _prior_offer_state(db, task, config=config, now=now)
    excluded = [rid for rid, state in prior.items() if state != "REOFFERABLE"]
    holding_live_offer = select(DispatchOffer.rider_id).where(
        DispatchOffer.status == "OFFERED"
    )
    query = (
        select(RiderProfile, RiderAvailability)
        .join(RiderAvailability, RiderAvailability.rider_id == RiderProfile.id)
        .where(
            RiderProfile.status == "APPROVED",
            RiderAvailability.is_online.is_(True),
            RiderAvailability.last_location_at.is_not(None),
            RiderAvailability.last_location_at >= fresh_after,
            RiderAvailability.last_latitude.is_not(None),
            RiderAvailability.last_longitude.is_not(None),
            exists().where(
                RiderVehicle.rider_id == RiderProfile.id,
                RiderVehicle.is_active.is_(True),
            ),
            ~exists().where(
                DeliveryTask.assigned_rider_id == RiderProfile.id,
                DeliveryTask.status.in_(
                    [status.value for status in ACTIVE_ASSIGNMENT_STATUSES]
                ),
            ),
            RiderProfile.id.not_in(excluded) if excluded else True,
            RiderProfile.id.not_in(holding_live_offer),
        )
    )

    distances: dict[UUID, int] = {}
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        point = func.ST_GeogFromText(f"POINT({pickup_lng} {pickup_lat})")
        query = query.add_columns(
            func.ST_Distance(RiderAvailability.location_geography, point).label(
                "distance_m"
            )
        ).where(
            func.ST_DWithin(
                RiderAvailability.location_geography, point, max_ring_m
            )
        )
        rows = db.execute(query).all()
        for rider, availability, distance_m in rows:
            if distance_m is not None:
                distances[rider.id] = round(float(distance_m))
        pairs = [(rider, availability) for rider, availability, _ in rows]
    else:
        pairs = [(rider, availability) for rider, availability in db.execute(query).all()]

    order = _task_order(db, task)
    candidates: list[Candidate] = []
    for rider, availability in pairs:
        if _cod_cash_blocked(
            db, order=order, rider=rider, config=config, now=now
        ):
            continue
        distance_m = distances.get(rider.id)
        if distance_m is None:
            distance_m = _haversine_m(
                float(availability.last_latitude),
                float(availability.last_longitude),
                pickup_lat,
                pickup_lng,
            )
        ring_m = next(
            (ring for ring in config.ring_radii_m if distance_m <= ring), None
        )
        if ring_m is None:
            continue
        idle_since = (
            _aware(availability.idle_since)
            or _aware(availability.online_since)
            or _EPOCH
        )
        candidates.append(
            Candidate(
                rider_id=rider.id,
                distance_m=distance_m,
                ring_m=ring_m,
                idle_since=idle_since,
                is_reoffer=prior.get(rider.id) == "REOFFERABLE",
            )
        )
    candidates.sort(
        key=lambda c: (
            c.is_reoffer,
            c.ring_m,
            c.distance_m // _FAIRNESS_BUCKET_M,
            c.idle_since,
            c.distance_m,
        )
    )
    return candidates


def eligibility_diagnostics(
    db: Session,
    task: DeliveryTask,
    *,
    config: DispatchConfig,
    now: datetime | None = None,
    rider_limit: int = 200,
) -> list[dict]:
    """Why each rider is / is not eligible for a SEARCHING task.

    Admin-only diagnostics (endpoint is permission-gated + audited):
    rider name and verdict only — no phone, no street address, no
    exact coordinates (distance to pickup is enough to act on).
    Mirrors ``_eligible_candidates`` gates one by one.
    """
    now = now or datetime.now(UTC)
    order = _task_order(db, task)
    prior = _prior_offer_state(db, task, config=config, now=now)
    max_ring_m = max(config.ring_radii_m)
    riders = db.scalars(
        select(RiderProfile)
        .where(RiderProfile.status != "REJECTED")
        .order_by(RiderProfile.created_at.asc())
        .limit(rider_limit)
    ).all()
    availability = {
        a.rider_id: a for a in db.scalars(select(RiderAvailability)).all()
    }
    vehicle_riders = set(
        db.scalars(
            select(RiderVehicle.rider_id).where(
                RiderVehicle.is_active.is_(True)
            )
        ).all()
    )
    active_riders = set(
        db.scalars(
            select(DeliveryTask.assigned_rider_id).where(
                DeliveryTask.assigned_rider_id.is_not(None),
                DeliveryTask.status.in_(
                    [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]
                ),
            )
        ).all()
    )
    holding_live = set(
        db.scalars(
            select(DispatchOffer.rider_id).where(
                DispatchOffer.status == "OFFERED"
            )
        ).all()
    )
    out: list[dict] = []
    for rider in riders:
        avail = availability.get(rider.id)
        reasons: list[str] = []
        if rider.status != "APPROVED":
            reasons.append(f"Not approved ({rider.status})")
        is_online = bool(avail and avail.is_online)
        if not is_online:
            reasons.append("Offline")
        last_at = _aware(avail.last_location_at) if avail else None
        age = int((now - last_at).total_seconds()) if last_at else None
        if last_at is None:
            reasons.append("No location fix yet")
        elif age is not None and age > config.location_freshness_seconds:
            reasons.append(
                f"Location stale ({age}s old, needs "
                f"≤{config.location_freshness_seconds}s)"
            )
        accuracy_m = avail.last_accuracy_m if avail else None
        if accuracy_m is not None and accuracy_m > 1000:
            reasons.append(
                f"GPS accuracy too vague (±{accuracy_m} m, needs "
                "≤1000 m) — fix likely wrong-place"
            )
        if rider.id not in vehicle_riders:
            reasons.append("No active vehicle")
        if rider.id in active_riders:
            reasons.append("On an active delivery")
        if rider.id in holding_live:
            reasons.append("Holding a live offer")
        state = prior.get(rider.id)
        if state == "DECLINED":
            reasons.append("Declined this task (never re-offered)")
        elif state == "COOLDOWN":
            reasons.append(
                "Offer expired; re-offer cooldown "
                f"({config.reoffer_cooldown_seconds}s) not yet passed"
            )
        elif state in ("CANCELLED", "ACCEPTED"):
            reasons.append("Previously offered this task (excluded)")
        distance_m: int | None = None
        if (
            avail is not None
            and avail.last_latitude is not None
            and avail.last_longitude is not None
            and task.pickup_latitude is not None
            and task.pickup_longitude is not None
        ):
            distance_m = _haversine_m(
                float(avail.last_latitude),
                float(avail.last_longitude),
                float(task.pickup_latitude),
                float(task.pickup_longitude),
            )
            if distance_m > max_ring_m:
                reasons.append(
                    f"Too far from pickup ({distance_m} m, max ring "
                    f"{max_ring_m} m)"
                )
        if order is not None and order.payment_method == "COD_CASH":
            cod_state = rider_cod_state(
                db, rider=rider, config=config.money, now=now
            )
            eligible, reason = cod_state.eligible_for(
                order.cod_amount_pesewas
            )
            if not eligible:
                reasons.append(f"COD cash blocked: {reason}")
        out.append(
            {
                "rider_id": rider.id,
                "rider_name": f"{rider.first_name} {rider.last_name}",
                "eligible": not reasons,
                "is_reoffer": state == "REOFFERABLE" and not reasons,
                "reasons": reasons,
                "is_online": is_online,
                "location_age_seconds": age,
                "location_accuracy_m": (
                    avail.last_accuracy_m if avail else None
                ),
                "distance_to_pickup_m": distance_m,
            }
        )
    out.sort(key=lambda r: (not r["eligible"], r["rider_name"]))
    return out


def _live_offer_for_task(db: Session, task_id: UUID) -> DispatchOffer | None:
    return db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.task_id == task_id, DispatchOffer.status == "OFFERED"
        )
    )


def _expire_offer(db: Session, offer: DispatchOffer, now: datetime) -> None:
    db.execute(
        update(DispatchOffer)
        .where(DispatchOffer.id == offer.id, DispatchOffer.status == "OFFERED")
        .values(status="EXPIRED", responded_at=now, updated_at=now)
    )
    db.flush()
    db.refresh(offer)


def ensure_offer(
    db: Session,
    task: DeliveryTask,
    *,
    config: DispatchConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> DispatchOffer | None:
    """Make sure a SEARCHING task has a live offer, or expire the search.

    Returns the live offer, or None when no eligible rider is available
    yet or the search has expired (EXPIRED_NO_RIDER after the D5
    10-minute timeout, measured from ``searching_started_at`` which is
    preserved across reassignment per design §3).
    """
    now = now or datetime.now(UTC)
    order = _task_order(db, task)
    if (
        order is not None
        and order.payment_method == "MOMO_PREPAID"
        and order.payment_state != "PAID"
    ):
        # Prepaid-captured-before-searching guard (defence in depth:
        # confirm keeps prepaid in DRAFT_QUOTE until capture).
        return None
    if task.status != DeliveryStatus.SEARCHING.value:
        live = _live_offer_for_task(db, task.id)
        if live is not None:
            live.status = "CANCELLED"
            live.responded_at = now
            live.updated_at = now
            db.flush()
        return None

    live = _live_offer_for_task(db, task.id)
    if live is not None:
        if _aware(live.expires_at) > now:
            return live
        _expire_offer(db, live, now)

    searching_started_at = _aware(task.searching_started_at)
    if (
        searching_started_at is not None
        and now - searching_started_at
        >= timedelta(seconds=config.search_timeout_seconds)
    ):
        transition(
            db,
            task,
            DeliveryStatus.EXPIRED_NO_RIDER,
            actor_type=ActorType.SYSTEM,
            reason="No rider accepted within the search timeout",
            metadata={"search_timeout_seconds": config.search_timeout_seconds},
            now=now,
        )
        _mirror_order_status(db, task)
        if order is not None and order.payment_method == "MOMO_PREPAID":
            # Prepaid auto-refund on no-rider expiry (design §2).
            auto_refund_escrow_remainder(
                db,
                order=order,
                reason="No rider found; prepaid delivery fee refunded",
                idempotency_key=f"no-rider-refund:{order.id}",
                config=config.money,
                now=now,
            )
        notify_no_rider(db, task=task, sms_encryption_key=sms_encryption_key, now=now)
        return None

    candidates = _eligible_candidates(db, task, config=config, now=now)
    if not candidates:
        return None
    best = candidates[0]
    offer = DispatchOffer(
        id=uuid4(),
        task_id=task.id,
        rider_id=best.rider_id,
        status="OFFERED",
        ring_m=best.ring_m,
        distance_m=best.distance_m,
        offered_at=now,
        expires_at=now + timedelta(seconds=config.offer_expiry_seconds),
        created_at=now,
        updated_at=now,
    )
    try:
        with db.begin_nested():
            db.add(offer)
            db.flush()
    except IntegrityError:
        # A concurrent sweep won the one-live-offer race; use its offer.
        return _live_offer_for_task(db, task.id)
    if config.web_push_enabled or config.fcm_enabled:
        # Same transaction as the offer row: a rolled-back offer never
        # pushes, a committed one is queued before the caller commits.
        # TTL = the offer's remaining life; never sent after expiry.
        rider = db.get(RiderProfile, best.rider_id)
        if rider is not None:
            notify_rider_offer(
                db,
                rider_user_id=rider.user_id,
                offer_id=offer.id,
                offer_expires_at=offer.expires_at,
                now=now,
                web=config.web_push_enabled,
                fcm=config.fcm_enabled,
            )
    return offer


def _rider_is_eligible(
    db: Session, rider: RiderProfile, *, config: DispatchConfig, now: datetime
) -> bool:
    if rider.status != "APPROVED":
        return False
    availability = _availability(db, rider.id)
    if availability is None or not availability.is_online:
        return False
    last_location_at = _aware(availability.last_location_at)
    if last_location_at is None:
        return False
    if now - last_location_at > timedelta(
        seconds=config.location_freshness_seconds
    ):
        return False
    has_vehicle = db.scalar(
        select(
            exists().where(
                RiderVehicle.rider_id == rider.id,
                RiderVehicle.is_active.is_(True),
            )
        )
    )
    if not has_vehicle:
        return False
    return not _has_active_delivery(db, rider.id)


def _owned_live_offer(
    db: Session, offer_id: UUID, rider: RiderProfile
) -> DispatchOffer:
    offer = db.get(DispatchOffer, offer_id)
    if offer is None or offer.rider_id != rider.id:
        raise OfferNotFound("Offer not found")
    return offer


def accept_offer(
    db: Session,
    *,
    offer_id: UUID,
    rider: RiderProfile,
    config: DispatchConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> tuple[DispatchOffer, DeliveryTask]:
    """Accept a live offer: claim the task race-safely (design §3)."""
    now = now or datetime.now(UTC)
    offer = _owned_live_offer(db, offer_id, rider)
    if offer.status != "OFFERED":
        raise OfferNotLive(f"Offer is {offer.status}, not OFFERED")
    task = db.get(DeliveryTask, offer.task_id)
    if _aware(offer.expires_at) <= now:
        _expire_offer(db, offer, now)
        if task is not None:
            ensure_offer(db, task, config=config, now=now)
        raise OfferExpired("This offer has expired")
    if task is None or task.status != DeliveryStatus.SEARCHING.value:
        offer.status = "CANCELLED"
        offer.responded_at = now
        offer.updated_at = now
        db.flush()
        raise OfferTaken("This delivery is no longer available")
    if not _rider_is_eligible(db, rider, config=config, now=now):
        raise RiderNotEligible("Rider is not currently eligible for dispatch")
    if _cod_cash_blocked(
        db, order=_task_order(db, task), rider=rider, config=config, now=now
    ):
        raise RiderNotEligible(
            "Rider is not eligible for COD cash work right now "
            "(cash cap, overdue remittance or probation limit)"
        )

    claimed = db.execute(
        update(DispatchOffer)
        .where(DispatchOffer.id == offer.id, DispatchOffer.status == "OFFERED")
        .values(status="ACCEPTED", responded_at=now, updated_at=now)
    )
    if claimed.rowcount != 1:
        raise OfferTaken("This offer was already answered")
    db.flush()
    try:
        with db.begin_nested():
            transition(
                db,
                task,
                DeliveryStatus.ASSIGNED,
                actor_type=ActorType.RIDER,
                actor_user_id=rider.user_id,
                actor_rider_id=rider.id,
                assigned_rider_id=rider.id,
                idempotency_key=f"dispatch-offer:{offer.id}:accept",
                metadata={"offer_id": str(offer.id), "ring_m": offer.ring_m},
                now=now,
            )
    except (DeliveryError, IntegrityError) as exc:
        # Lost the claim race (task taken, or one-active-delivery index).
        offer.status = "CANCELLED"
        offer.responded_at = now
        offer.updated_at = now
        db.flush()
        raise OfferTaken("This delivery is no longer available") from exc

    availability = _availability(db, rider.id)
    if availability is not None:
        availability.idle_since = None
        availability.updated_at = now
    _mirror_order_status(db, task)
    # SMS matrix (design §4, slice 6): sender + recipient assigned.
    notify_rider_assigned(
        db, task=task, rider=rider, sms_encryption_key=sms_encryption_key, now=now
    )
    if config.web_push_enabled or config.fcm_enabled:
        order = _task_order(db, task)
        if order is not None:
            notify_sender_assigned(
                db,
                sender_user_id=order.customer_user_id,
                task_id=task.id,
                reference=order.reference,
                order_id=order.id,
                now=now,
                web=config.web_push_enabled,
                fcm=config.fcm_enabled,
            )
    db.flush()
    db.refresh(offer)
    return offer, task


def decline_offer(
    db: Session,
    *,
    offer_id: UUID,
    rider: RiderProfile,
    reason: str | None = None,
    config: DispatchConfig,
    now: datetime | None = None,
) -> tuple[DispatchOffer, DispatchOffer | None]:
    """Decline a live offer and cascade to the next candidate at once."""
    now = now or datetime.now(UTC)
    offer = _owned_live_offer(db, offer_id, rider)
    if offer.status != "OFFERED":
        raise OfferNotLive(f"Offer is {offer.status}, not OFFERED")
    task = db.get(DeliveryTask, offer.task_id)
    if _aware(offer.expires_at) <= now:
        _expire_offer(db, offer, now)
        if task is not None:
            ensure_offer(db, task, config=config, now=now)
        raise OfferExpired("This offer has expired")
    declined = db.execute(
        update(DispatchOffer)
        .where(DispatchOffer.id == offer.id, DispatchOffer.status == "OFFERED")
        .values(
            status="DECLINED",
            responded_at=now,
            decline_reason=reason,
            updated_at=now,
        )
    )
    if declined.rowcount != 1:
        raise OfferTaken("This offer was already answered")
    db.flush()
    db.refresh(offer)
    next_offer = (
        ensure_offer(db, task, config=config, now=now) if task is not None else None
    )
    return offer, next_offer


def release_assignment(
    db: Session,
    *,
    task: DeliveryTask,
    rider: RiderProfile,
    reason: str | None = None,
    config: DispatchConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> DispatchOffer | None:
    """Rider cancels pre-pickup: task returns to SEARCHING for reassignment.

    The original search clock is preserved (design §3), so a task whose
    search began longer than the timeout ago expires instead of being
    re-offered. The cancelling rider is not re-offered the task.
    """
    now = now or datetime.now(UTC)
    transition(
        db,
        task,
        DeliveryStatus.SEARCHING,
        actor_type=ActorType.RIDER,
        actor_user_id=rider.user_id,
        actor_rider_id=rider.id,
        reason=reason,
        metadata={"reassignment": True},
        now=now,
    )
    availability = _availability(db, rider.id)
    if availability is not None and availability.is_online:
        availability.idle_since = now
        availability.updated_at = now
    _mirror_order_status(db, task)
    notify_reassignment(db, task=task, sms_encryption_key=sms_encryption_key, now=now)
    db.flush()
    return ensure_offer(
        db, task, config=config, sms_encryption_key=sms_encryption_key, now=now
    )


def current_offer_for_rider(
    db: Session,
    *,
    rider: RiderProfile,
    config: DispatchConfig,
    now: datetime | None = None,
) -> DispatchOffer | None:
    """The rider's live offer, expiring and cascading a stale one."""
    now = now or datetime.now(UTC)
    offer = db.scalar(
        select(DispatchOffer).where(
            DispatchOffer.rider_id == rider.id, DispatchOffer.status == "OFFERED"
        )
    )
    if offer is None:
        return None
    if _aware(offer.expires_at) <= now:
        _expire_offer(db, offer, now)
        task = db.get(DeliveryTask, offer.task_id)
        if task is not None:
            ensure_offer(db, task, config=config, now=now)
        return None
    return offer


def sweep(
    db: Session,
    *,
    config: DispatchConfig,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """One DB-driven dispatch pass (worker entry point, no Redis in v1).

    Cancels live offers on tasks that left SEARCHING, then ensures every
    SEARCHING task (oldest first, batched) has a live offer or expires.
    """
    now = now or datetime.now(UTC)
    counts = {"offered": 0, "waiting": 0, "expired_no_rider": 0, "cancelled": 0}

    stale = db.scalars(
        select(DispatchOffer)
        .join(DeliveryTask, DeliveryTask.id == DispatchOffer.task_id)
        .where(
            DispatchOffer.status == "OFFERED",
            DeliveryTask.status != DeliveryStatus.SEARCHING.value,
        )
    ).all()
    for offer in stale:
        offer.status = "CANCELLED"
        offer.responded_at = now
        offer.updated_at = now
        counts["cancelled"] += 1
    if stale:
        db.flush()

    tasks = db.scalars(
        select(DeliveryTask)
        .where(DeliveryTask.status == DeliveryStatus.SEARCHING.value)
        .order_by(DeliveryTask.searching_started_at.asc(), DeliveryTask.created_at.asc())
        .limit(config.sweep_batch_size)
    ).all()
    for task in tasks:
        offer = ensure_offer(
            db, task, config=config, sms_encryption_key=sms_encryption_key, now=now
        )
        if task.status == DeliveryStatus.EXPIRED_NO_RIDER.value:
            counts["expired_no_rider"] += 1
        elif offer is not None:
            counts["offered"] += 1
        else:
            counts["waiting"] += 1
    db.flush()
    return counts
