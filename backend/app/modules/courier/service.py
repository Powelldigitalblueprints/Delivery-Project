"""Courier quote + confirm service (design §1, §2, §5).

Callers own the transaction: this module flushes but never commits,
matching the delivery task service. Confirm creates the order, generates
the pickup code + delivery PIN (hashed at rest, PIN on every payment
method), creates the delivery task and moves it DRAFT_QUOTE -> SEARCHING,
and enqueues the recipient PIN SMS in the same transaction when SMS
encryption is configured. Slice 6 adds the recipient tracking share
link at confirm (hashed at rest, plain token returned once and put in
the PIN SMS when a public base URL is configured). Slice 7: COD orders
enter SEARCHING at confirm, but prepaid (MOMO_PREPAID) orders stay in
DRAFT_QUOTE until the payment webhook captures — prepaid must never be
dispatched before capture. Quote-time D4/D9 caps use the settled
2026-12-23 recommended-package config defaults.
"""

import math
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.courier.codes import (
    PURPOSE_DELIVERY_PIN,
    PURPOSE_PICKUP_CODE,
    generate_code,
    hash_code,
)
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import (
    DistanceProvider,
    HaversineRoadFactorProvider,
    PricingConfig,
    compute_delivery_fee_pesewas,
    compute_rider_earnings_pesewas,
)
from app.modules.courier.schemas import CourierQuoteCreate
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import create_delivery_task, transition
from app.modules.deliveries.state_machine import (
    TERMINAL_STATUSES,
    ActorType,
    DeliveryStatus,
)
from app.modules.identity.models import User
from app.modules.identity.notifications import enqueue_sms
from app.modules.identity.phone_numbers import (
    InvalidPhoneNumber,
    normalize_ghana_mobile_number,
)
from app.modules.money.config import MoneyConfig
from app.modules.tracking.service import (
    TrackingConfig,
    create_share_link,
    tracking_url,
)

# Unambiguous alphabet for spoken references (no 0/O, 1/I/L).
_REFERENCE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class CourierError(Exception):
    """Base error with a stable machine code for the API layer (design §6)."""

    code = "COURIER_ERROR"
    status_code = 422


class QuoteNotFound(CourierError):
    code = "QUOTE_NOT_FOUND"
    status_code = 404


class OrderNotFound(CourierError):
    code = "ORDER_NOT_FOUND"
    status_code = 404


class QuoteExpired(CourierError):
    code = "QUOTE_EXPIRED"
    status_code = 409


class QuoteAlreadyConfirmed(CourierError):
    code = "QUOTE_ALREADY_CONFIRMED"
    status_code = 409


class InvalidPhone(CourierError):
    code = "INVALID_PHONE"
    status_code = 422


class CodLimitExceeded(CourierError):
    # Decision D9 settled 2026-12-23 (recommended package) per-order COD limits.
    code = "COD_LIMIT_EXCEEDED"
    status_code = 422


class DeclaredValueExceedsCap(CourierError):
    # Decision D4 settled 2026-12-23 (recommended package) declared-value acceptance cap.
    code = "DECLARED_VALUE_EXCEEDS_CAP"
    status_code = 422


class OrderNotActive(CourierError):
    code = "ORDER_NOT_ACTIVE"
    status_code = 409


class CodeReissueLimitExceeded(CourierError):
    code = "CODE_REISSUE_LIMIT_EXCEEDED"
    status_code = 429


class CodeReissueCooldown(CourierError):
    code = "CODE_REISSUE_COOLDOWN"
    status_code = 429


class ProtectionRequiresDeclaredValue(CourierError):
    # Slice 8, decision D4 (settled 2026-12-23): protection prices off declared value.
    code = "PROTECTION_REQUIRES_DECLARED_VALUE"
    status_code = 422


def quote_eta(quote: CourierQuote) -> tuple[int | None, str | None]:
    """(eta_minutes, eta_source) recorded on the quote at pricing time.

    Only a routed duration produces an ETA; the straight-line
    fallback returns (None, None) so no client can present an
    invented ETA as routed. Read from the pricing snapshot, where
    create_quote records the routing result alongside the fare inputs.
    """
    routing = (quote.pricing_snapshot or {}).get("routing") or {}
    duration = routing.get("duration_seconds")
    if routing.get("source") != "OSRM_ROAD" or not isinstance(duration, (int, float)):
        return None, None
    return max(1, math.ceil(duration / 60)), "OSRM_ROAD"


def _normalize_phone(value: str) -> str:
    try:
        return normalize_ghana_mobile_number(value)
    except InvalidPhoneNumber as exc:
        raise InvalidPhone(str(exc)) from exc


def create_quote(
    db: Session,
    *,
    customer: User,
    payload: CourierQuoteCreate,
    config: PricingConfig,
    distance_provider: DistanceProvider | None = None,
    money_config: MoneyConfig | None = None,
    now: datetime | None = None,
) -> CourierQuote:
    """Price a courier request and store the immutable quote snapshot."""
    now = now or datetime.now(UTC)
    money_config = money_config or MoneyConfig()
    # D4/D9 settled 2026-12-23 (recommended package) caps, enforced as config defaults:
    # above-cap parcels/COD are refused at quote, never silently carried.
    # Slice 8: buying declared-value protection raises the acceptance
    # cap to the protected maximum (brief D4 recommended).
    protection_selected = payload.declared_value_protection
    declared_cap = money_config.declared_value_cap_for(
        protection_selected=protection_selected
    )
    if payload.package.declared_value_pesewas > declared_cap:
        raise DeclaredValueExceedsCap(
            "Declared value exceeds the accepted cap of "
            f"{declared_cap} pesewas"
        )
    if protection_selected and payload.package.declared_value_pesewas <= 0:
        raise ProtectionRequiresDeclaredValue(
            "Declared-value protection requires a declared value above zero"
        )
    protection_fee = (
        money_config.protection_fee_for(payload.package.declared_value_pesewas)
        if protection_selected
        else 0
    )
    cod_limit = money_config.cod_limit_for(payload.payment_method)
    if cod_limit is not None and payload.cod_amount_pesewas > cod_limit:
        raise CodLimitExceeded(
            f"COD amount exceeds the {payload.payment_method} limit of "
            f"{cod_limit} pesewas"
        )
    provider = distance_provider or HaversineRoadFactorProvider(config.road_factor)
    estimate = provider.estimate(
        pickup_latitude=payload.pickup.latitude,
        pickup_longitude=payload.pickup.longitude,
        dropoff_latitude=payload.dropoff.latitude,
        dropoff_longitude=payload.dropoff.longitude,
    )
    delivery_fee = compute_delivery_fee_pesewas(estimate.distance_m, config)
    rider_earnings = compute_rider_earnings_pesewas(delivery_fee, config)
    # Cash-COD fee (decision D9 (settled 2026-12-23)), paid by the delivery-fee payer and
    # stated at booking: collectable at the door only when the recipient
    # is the fee payer.
    cod_fee = money_config.cod_fee_for(payload.payment_method)
    # The protection fee is sender-paid at booking (prepaid intent, or
    # escrow/receivable at settlement for COD); it is never part of the
    # door-collectable total, whoever pays the delivery fee.
    total_collectable = payload.cod_amount_pesewas + (
        delivery_fee + cod_fee if payload.delivery_fee_payer == "RECIPIENT" else 0
    )
    quote = CourierQuote(
        id=uuid4(),
        customer_user_id=customer.id,
        status="QUOTED",
        sender_name=payload.sender_name,
        sender_phone_e164=_normalize_phone(payload.sender_phone),
        recipient_name=payload.recipient_name,
        recipient_phone_e164=_normalize_phone(payload.recipient_phone),
        pickup_address_text=payload.pickup.address_text,
        pickup_area=payload.pickup.area,
        pickup_city=payload.pickup.city,
        pickup_landmark=payload.pickup.landmark,
        pickup_ghana_post_gps=payload.pickup.ghana_post_gps,
        pickup_latitude=Decimal(str(payload.pickup.latitude)),
        pickup_longitude=Decimal(str(payload.pickup.longitude)),
        dropoff_address_text=payload.dropoff.address_text,
        dropoff_area=payload.dropoff.area,
        dropoff_city=payload.dropoff.city,
        dropoff_landmark=payload.dropoff.landmark,
        dropoff_ghana_post_gps=payload.dropoff.ghana_post_gps,
        dropoff_latitude=Decimal(str(payload.dropoff.latitude)),
        dropoff_longitude=Decimal(str(payload.dropoff.longitude)),
        package_category=payload.package.category,
        package_description=payload.package.description,
        package_weight_kg=Decimal(str(payload.package.weight_kg)),
        package_size_band=payload.package.size_band,
        declared_value_pesewas=payload.package.declared_value_pesewas,
        protection_selected=protection_selected,
        protection_fee_pesewas=protection_fee,
        package_fragile=payload.package.fragile,
        package_photo_key=payload.package.photo_key,
        attestation_version=payload.package.attestation_version,
        attested_at=now,
        leave_at_door=payload.leave_at_door,
        leave_at_door_instruction=payload.leave_at_door_instruction,
        leave_at_door_consented_at=now if payload.leave_at_door else None,
        straight_line_m=estimate.straight_line_m,
        distance_m=estimate.distance_m,
        distance_source=estimate.source,
        # Fare inputs + routing result snapshot: source and routed
        # duration (null on the straight-line fallback) stay auditable
        # on the quote without a schema migration.
        pricing_snapshot={
            **config.snapshot(),
            "routing": {
                "source": estimate.source,
                "straight_line_m": estimate.straight_line_m,
                "distance_m": estimate.distance_m,
                "duration_seconds": estimate.duration_seconds,
            },
        },
        delivery_fee_pesewas=delivery_fee,
        rider_earnings_estimate_pesewas=rider_earnings,
        cod_amount_pesewas=payload.cod_amount_pesewas,
        cod_fee_pesewas=cod_fee,
        total_collectable_pesewas=total_collectable,
        currency="GHS",
        payment_method=payload.payment_method,
        delivery_fee_payer=payload.delivery_fee_payer,
        quoted_at=now,
        expires_at=now + timedelta(seconds=config.quote_ttl_seconds),
        created_at=now,
        updated_at=now,
    )
    db.add(quote)
    db.flush()
    return quote


def _generate_reference(db: Session) -> str:
    for _ in range(20):
        reference = "PD-" + "".join(
            secrets.choice(_REFERENCE_ALPHABET) for _ in range(6)
        )
        exists = db.scalar(
            select(CourierOrder.id).where(CourierOrder.reference == reference)
        )
        if exists is None:
            return reference
    raise CourierError("Could not allocate an order reference")


@dataclass
class ConfirmResult:
    order: CourierOrder
    quote: CourierQuote
    # Plain codes exist only on the first confirm; replays return None.
    pickup_code: str | None
    delivery_pin: str | None
    replayed: bool
    # Slice 6: plain tracking token/URL, first confirm only.
    tracking_token: str | None = None
    tracking_url: str | None = None


def confirm_order(
    db: Session,
    *,
    customer: User,
    quote_id: UUID,
    pepper: str,
    sms_encryption_key: str | None = None,
    idempotency_key: str | None = None,
    tracking_config: TrackingConfig | None = None,
    now: datetime | None = None,
) -> ConfirmResult:
    """Confirm a quote into an order + SEARCHING delivery task.

    Idempotent on (customer, idempotency_key): a replay returns the
    recorded order without regenerating codes or re-sending the PIN SMS.
    """
    now = now or datetime.now(UTC)

    if idempotency_key is not None:
        existing = db.scalar(
            select(CourierOrder).where(
                CourierOrder.customer_user_id == customer.id,
                CourierOrder.confirm_idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            quote = db.get(CourierQuote, existing.quote_id)
            return ConfirmResult(existing, quote, None, None, replayed=True)

    quote = db.scalar(
        select(CourierQuote).where(
            CourierQuote.id == quote_id,
            CourierQuote.customer_user_id == customer.id,
        )
    )
    if quote is None:
        raise QuoteNotFound("Quote not found")
    if quote.status == "CONFIRMED":
        raise QuoteAlreadyConfirmed("This quote has already been confirmed")
    expires_at = quote.expires_at
    if expires_at.tzinfo is None:  # SQLite drops tzinfo; stored values are UTC.
        expires_at = expires_at.replace(tzinfo=UTC)
    if now >= expires_at:
        raise QuoteExpired("This quote has expired; request a new quote")

    reference = _generate_reference(db)
    pickup_code = generate_code()
    delivery_pin = generate_code()
    order = CourierOrder(
        id=uuid4(),
        reference=reference,
        customer_user_id=customer.id,
        quote_id=quote.id,
        # Placeholder until the task exists; replaced below before flush
        # of the order row itself is required by the FK. The task is
        # created first in practice via source_id=order.id.
        delivery_task_id=uuid4(),
        # Prepaid stays DRAFT_QUOTE until capture (slice 7 guard).
        status=(
            DeliveryStatus.DRAFT_QUOTE.value
            if quote.payment_method == "MOMO_PREPAID"
            else DeliveryStatus.SEARCHING.value
        ),
        payment_method=quote.payment_method,
        payment_state=(
            "AWAITING_PREPAYMENT"
            if quote.payment_method == "MOMO_PREPAID"
            else "COD_DUE_ON_DELIVERY"
        ),
        delivery_fee_pesewas=quote.delivery_fee_pesewas,
        cod_amount_pesewas=quote.cod_amount_pesewas,
        cod_fee_pesewas=quote.cod_fee_pesewas,
        protection_selected=quote.protection_selected,
        protection_fee_pesewas=quote.protection_fee_pesewas,
        total_collectable_pesewas=quote.total_collectable_pesewas,
        currency=quote.currency,
        pickup_code_hash=hash_code(
            pickup_code,
            purpose=PURPOSE_PICKUP_CODE,
            order_reference=reference,
            pepper=pepper,
        ),
        delivery_pin_hash=hash_code(
            delivery_pin,
            purpose=PURPOSE_DELIVERY_PIN,
            order_reference=reference,
            pepper=pepper,
        ),
        codes_generated_at=now,
        confirm_idempotency_key=idempotency_key,
        confirmed_at=now,
        created_at=now,
        updated_at=now,
    )

    task = create_delivery_task(
        db,
        source_type="COURIER",
        source_id=order.id,
        pickup_address_text=_snapshot_text(
            quote.pickup_address_text, quote.pickup_area, quote.pickup_city
        ),
        pickup_latitude=Decimal(str(quote.pickup_latitude)),
        pickup_longitude=Decimal(str(quote.pickup_longitude)),
        dropoff_address_text=_snapshot_text(
            quote.dropoff_address_text, quote.dropoff_area, quote.dropoff_city
        ),
        dropoff_latitude=Decimal(str(quote.dropoff_latitude)),
        dropoff_longitude=Decimal(str(quote.dropoff_longitude)),
        actor_type=ActorType.SENDER,
        actor_user_id=customer.id,
        now=now,
    )
    order.delivery_task_id = task.id
    db.add(order)
    db.flush()

    if quote.payment_method != "MOMO_PREPAID":
        transition(
            db,
            task,
            DeliveryStatus.SEARCHING,
            actor_type=ActorType.SENDER,
            actor_user_id=customer.id,
            idempotency_key=f"courier-confirm:{order.id}",
            metadata={"order_reference": reference, "quote_id": str(quote.id)},
            now=now,
        )
    # MOMO_PREPAID: task remains DRAFT_QUOTE; the capture webhook moves
    # it to SEARCHING (money.service._apply_capture).

    tracking_config = tracking_config or TrackingConfig()
    _link, tracking_token = create_share_link(
        db,
        task=task,
        order=order,
        created_by_user_id=customer.id,
        config=tracking_config,
        now=now,
    )
    share_url = tracking_url(tracking_config, tracking_token)

    quote.status = "CONFIRMED"
    quote.confirmed_at = now
    quote.confirmed_order_id = order.id
    quote.updated_at = now

    if sms_encryption_key:
        enqueue_sms(
            db,
            recipient=quote.recipient_phone_e164,
            message=(
                f"Project Delivery: {quote.sender_name} is sending you a package "
                f"({reference}). Your delivery PIN is {delivery_pin}. "
                "Give it to the rider only when you receive your package."
                + (f" Track it here: {share_url}" if share_url else "")
            ),
            encryption_key=sms_encryption_key,
            now=now,
        )
        order.pin_sms_enqueued = True

    db.flush()
    return ConfirmResult(
        order,
        quote,
        pickup_code,
        delivery_pin,
        replayed=False,
        tracking_token=tracking_token,
        tracking_url=share_url,
    )


def _snapshot_text(address_text: str, area: str, city: str) -> str:
    return f"{address_text}, {area}, {city}"[:480]


def get_owned_order(
    db: Session, *, customer: User, order_id: UUID
) -> tuple[CourierOrder, CourierQuote]:
    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id,
            CourierOrder.customer_user_id == customer.id,
        )
    )
    if order is None:
        raise OrderNotFound("Order not found")
    return order, db.get(CourierQuote, order.quote_id)


def list_owned_orders(
    db: Session, *, customer: User, limit: int = 50
) -> list[tuple[CourierOrder, CourierQuote]]:
    orders = db.scalars(
        select(CourierOrder)
        .where(CourierOrder.customer_user_id == customer.id)
        .order_by(CourierOrder.created_at.desc())
        .limit(limit)
    ).all()
    return [(order, db.get(CourierQuote, order.quote_id)) for order in orders]


@dataclass
class ReissueResult:
    order: CourierOrder
    pickup_code: str
    delivery_pin: str
    reissues_remaining: int
    pin_sms_enqueued: bool


def reissue_codes(
    db: Session,
    *,
    customer: User,
    order_id: UUID,
    pepper: str,
    sms_encryption_key: str | None = None,
    max_reissues: int = 3,
    cooldown_seconds: int = 60,
    now: datetime | None = None,
) -> ReissueResult:
    """Reissue pickup code + delivery PIN for the sender's own active order.

    Old codes are invalidated by replacing their hashes; attempt counters
    and locks reset so the new codes are usable. Rate-limited per order
    (max count + cooldown). Audited as a same-status delivery event with
    no code material. Plain codes return once, to the owning sender only;
    rider/admin APIs never carry them. Recipient gets the new PIN by SMS
    via the existing outbox when encryption is configured.
    """
    now = now or datetime.now(UTC)
    order, quote = get_owned_order(db, customer=customer, order_id=order_id)
    task = db.get(DeliveryTask, order.delivery_task_id)
    if task is None or DeliveryStatus(task.status) in TERMINAL_STATUSES:
        raise OrderNotActive("Codes can only be reissued for an active order")
    if order.codes_reissue_count >= max_reissues:
        raise CodeReissueLimitExceeded(
            f"Code reissue limit reached ({max_reissues} per order); "
            "contact support"
        )
    last = order.codes_reissued_at
    if last is not None:
        if last.tzinfo is None:  # SQLite drops tzinfo; stored values are UTC.
            last = last.replace(tzinfo=UTC)
        if now < last + timedelta(seconds=cooldown_seconds):
            raise CodeReissueCooldown(
                "Codes were just reissued; wait before reissuing again"
            )

    pickup_code = generate_code()
    delivery_pin = generate_code()
    order.pickup_code_hash = hash_code(
        pickup_code,
        purpose=PURPOSE_PICKUP_CODE,
        order_reference=order.reference,
        pepper=pepper,
    )
    order.delivery_pin_hash = hash_code(
        delivery_pin,
        purpose=PURPOSE_DELIVERY_PIN,
        order_reference=order.reference,
        pepper=pepper,
    )
    order.pickup_code_attempts = 0
    order.delivery_pin_attempts = 0
    order.pickup_code_locked_at = None
    order.delivery_pin_locked_at = None
    order.codes_generated_at = now
    order.codes_reissue_count += 1
    order.codes_reissued_at = now
    order.updated_at = now

    # Same-status audited event; CAS version bump keeps seq unique/ordered
    # against real transitions (admin ops pattern). No codes in metadata.
    result = db.execute(
        update(DeliveryTask)
        .where(
            DeliveryTask.id == task.id,
            DeliveryTask.status == task.status,
            DeliveryTask.version == task.version,
        )
        .values(version=DeliveryTask.version + 1, updated_at=now)
    )
    if result.rowcount != 1:
        raise OrderNotActive("Order changed concurrently; reload and retry")
    db.add(
        DeliveryEvent(
            id=uuid4(),
            seq=task.version + 1,
            task_id=task.id,
            actor_type=ActorType.SENDER.value,
            actor_user_id=customer.id,
            from_status=task.status,
            to_status=task.status,
            reason="Sender reissued pickup code and delivery PIN",
            event_metadata={
                "action": "codes_reissued",
                "reissue_count": order.codes_reissue_count,
            },
            created_at=now,
        )
    )

    sms_enqueued = False
    if sms_encryption_key:
        enqueue_sms(
            db,
            recipient=quote.recipient_phone_e164,
            message=(
                f"Project Delivery: your delivery PIN for {order.reference} "
                f"has changed. Your new delivery PIN is {delivery_pin}. "
                "Give it to the rider only when you receive your package. "
                "The old PIN no longer works."
            ),
            encryption_key=sms_encryption_key,
            now=now,
        )
        order.pin_sms_enqueued = True
        sms_enqueued = True

    db.flush()
    return ReissueResult(
        order=order,
        pickup_code=pickup_code,
        delivery_pin=delivery_pin,
        reissues_remaining=max_reissues - order.codes_reissue_count,
        pin_sms_enqueued=sms_enqueued,
    )
