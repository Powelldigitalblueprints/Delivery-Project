"""Rider job flow + code verification (design §2, §4, §6; slice 5).

Decisions baked in: D10 deliver-without-PIN is allowed only with a
reason + proof photo and is flagged ``proof_type=WITHOUT_PIN``; D7
phone numbers are revealed only to the assigned rider and every reveal
is logged (no masked-calling vendor in v1); D2 sender-cancel fee stage
is determined and recorded here. Slice 7: when ``JobConfig.money`` is
set (the API always sets it), completion requires the COD collection
recorded first, the delivery fee settles to the rider/platform, cancel
fees are charged (prepaid remainder auto-refunded), and wait/return
fees are charged on RETURNED. Without a money config the slice-5
record-only behaviour is preserved for unit tests.

Callers own the transaction (flush, never commit), except errors
flagged ``persist_changes`` whose side effects (a counted code attempt,
a lockout) must survive the error response.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.courier.codes import (
    PURPOSE_DELIVERY_PIN,
    PURPOSE_PICKUP_CODE,
    verify_code,
)
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryEvent, DeliveryTask
from app.modules.deliveries.service import DeliveryError, transition
from app.modules.deliveries.state_machine import (
    ACTIVE_ASSIGNMENT_STATUSES,
    PRE_PICKUP_STATUSES,
    TERMINAL_STATUSES,
    ActorType,
    DeliveryStatus,
)
from app.modules.dispatch.models import DispatchOffer
from app.modules.identity.models import User
from app.modules.identity.notifications import enqueue_sms
from app.modules.jobs.models import ContactReveal
from app.modules.money.config import MoneyConfig
from app.modules.money.models import CodCollection
from app.modules.money.service import (
    MoneyError,
    auto_refund_escrow_remainder,
    charge_cancel_fee,
    charge_fee,
    charge_wait_and_return_fees,
    cod_collection_settled,
    record_cod_collection,
    settle_delivery_fee,
    void_open_intents,
)
from app.modules.push.service import notify_sender_delivered
from app.modules.riders.models import RiderProfile


@dataclass(frozen=True)
class JobConfig:
    code_max_attempts: int = 5
    wait_free_minutes: int = 5
    # Slice 7 money wiring; the API layer always sets this from settings.
    money: MoneyConfig | None = None
    # Web Push enqueue gate: False (VAPID unset) = no outbox rows.
    web_push_enabled: bool = False
    fcm_enabled: bool = False

    @classmethod
    def from_settings(cls, settings) -> "JobConfig":
        return cls(
            code_max_attempts=settings.job_code_max_attempts,
            wait_free_minutes=settings.courier_wait_free_minutes,
            money=MoneyConfig.from_settings(settings),
            web_push_enabled=settings.web_push_enabled,
            fcm_enabled=settings.fcm_enabled,
        )


class JobError(Exception):
    code = "JOB_ERROR"
    status_code = 422
    persist_changes = False


class JobNotFound(JobError):
    code = "JOB_NOT_FOUND"
    status_code = 404


class NotAssignedRider(JobError):
    code = "NOT_ASSIGNED_RIDER"
    status_code = 403


class CodeMismatch(JobError):
    code = "CODE_MISMATCH"
    status_code = 422
    persist_changes = True  # the counted attempt must survive


class PinMismatch(CodeMismatch):
    code = "PIN_MISMATCH"


class PickupCodeMismatch(CodeMismatch):
    code = "PICKUP_CODE_MISMATCH"


class CodeLocked(JobError):
    code = "CODE_LOCKED"
    status_code = 409
    persist_changes = True


class WaitNotElapsed(JobError):
    code = "WAIT_NOT_ELAPSED"
    status_code = 409


def _money_error(exc: MoneyError) -> JobError:
    error = JobError(str(exc))
    error.code = exc.code
    error.status_code = exc.status_code
    return error


@dataclass
class JobContext:
    task: DeliveryTask
    order: CourierOrder
    quote: CourierQuote


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite drops tzinfo
        return value.replace(tzinfo=UTC)
    return value


def _load(db: Session, task_id: UUID) -> JobContext:
    task = db.get(DeliveryTask, task_id)
    if task is None or task.source_type != "COURIER" or task.source_id is None:
        raise JobNotFound("Delivery job not found")
    order = db.get(CourierOrder, task.source_id)
    if order is None:
        raise JobNotFound("Delivery job not found")
    return JobContext(task=task, order=order, quote=db.get(CourierQuote, order.quote_id))


def _require_assigned(ctx: JobContext, rider: RiderProfile) -> None:
    if ctx.task.assigned_rider_id != rider.id:
        raise NotAssignedRider("Only the assigned rider may access this job")


def _mirror(ctx: JobContext) -> None:
    ctx.order.status = ctx.task.status
    ctx.order.updated_at = datetime.now(UTC)


def _sms(
    db: Session,
    ctx: JobContext,
    *,
    to: str,
    message: str,
    encryption_key: str | None,
    now: datetime,
) -> None:
    """SMS matrix (design §4): same transaction as the state change."""
    if encryption_key:
        enqueue_sms(db, recipient=to, message=message, encryption_key=encryption_key, now=now)


def _replay(
    db: Session, ctx: JobContext, idempotency_key: str | None, to_status: DeliveryStatus
) -> bool:
    """True when this exact transition was already recorded under the key."""
    if not idempotency_key:
        return False
    existing = db.scalar(
        select(DeliveryEvent).where(
            DeliveryEvent.task_id == ctx.task.id,
            DeliveryEvent.idempotency_key == idempotency_key,
        )
    )
    if existing is None:
        return False
    if existing.to_status != to_status.value:
        raise JobError(
            f"Idempotency key already used for {existing.to_status}"
        )
    return True


def _transition(
    db: Session,
    ctx: JobContext,
    to_status: DeliveryStatus,
    *,
    rider: RiderProfile | None = None,
    sender: User | None = None,
    reason: str | None = None,
    proof_type: str | None = None,
    proof_photo_key: str | None = None,
    idempotency_key: str | None = None,
    metadata: dict | None = None,
    now: datetime,
) -> JobContext:
    if _replay(db, ctx, idempotency_key, to_status):
        db.refresh(ctx.task)
        _mirror(ctx)
        db.flush()
        return ctx
    try:
        transition(
            db,
            ctx.task,
            to_status,
            actor_type=ActorType.RIDER if rider is not None else ActorType.SENDER,
            actor_user_id=rider.user_id if rider is not None else sender.id,
            actor_rider_id=rider.id if rider is not None else None,
            reason=reason,
            proof_type=proof_type,
            proof_photo_key=proof_photo_key,
            idempotency_key=idempotency_key,
            metadata=metadata,
            now=now,
        )
    except DeliveryError as exc:
        error = JobError(str(exc))
        error.code = exc.code
        error.status_code = 409
        raise error from exc
    _mirror(ctx)
    db.flush()
    return ctx


def get_job(
    db: Session, *, task_id: UUID, rider: RiderProfile, now: datetime | None = None
) -> JobContext:
    """Full job detail for the assigned rider; phones revealed + logged (D7)."""
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    if DeliveryStatus(ctx.task.status) in TERMINAL_STATUSES:
        # Phones hide again after a terminal state (design §4).
        raise JobNotFound("Delivery job not found")
    db.add(
        ContactReveal(
            id=uuid4(),
            task_id=ctx.task.id,
            order_id=ctx.order.id,
            viewer_user_id=rider.user_id,
            viewer_role="RIDER",
            revealed_fields="sender_phone,recipient_phone",
            created_at=now or datetime.now(UTC),
        )
    )
    db.flush()
    return ctx


class NoCurrentJob(JobError):
    code = "NO_CURRENT_JOB"
    status_code = 404


def get_current_job(
    db: Session, *, rider: RiderProfile, now: datetime | None = None
) -> JobContext:
    """The rider's one active job (F3 gap); reveal logged like get_job."""
    task = db.scalar(
        select(DeliveryTask).where(
            DeliveryTask.assigned_rider_id == rider.id,
            DeliveryTask.status.in_(
                [status.value for status in ACTIVE_ASSIGNMENT_STATUSES]
            ),
        )
    )
    if task is None:
        raise NoCurrentJob("No current job")
    return get_job(db, task_id=task.id, rider=rider, now=now)


def _simple(
    db: Session,
    *,
    task_id: UUID,
    rider: RiderProfile,
    to_status: DeliveryStatus,
    stamp: str | None = None,
    idempotency_key: str | None = None,
    sms: tuple[str, str] | None = None,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    now = now or datetime.now(UTC)
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    ctx = _transition(
        db, ctx, to_status, rider=rider, idempotency_key=idempotency_key, now=now
    )
    if stamp is not None and getattr(ctx.task, stamp) is None:
        setattr(ctx.task, stamp, now)
    if sms is not None:
        _sms(db, ctx, to=sms[0], message=sms[1], encryption_key=sms_encryption_key, now=now)
    db.flush()
    return ctx


def arrive_pickup(db: Session, **kwargs) -> JobContext:
    return _simple(
        db, to_status=DeliveryStatus.ARRIVING_PICKUP, stamp="arriving_pickup_at", **kwargs
    )


def depart(db: Session, **kwargs) -> JobContext:
    return _simple(db, to_status=DeliveryStatus.EN_ROUTE, **kwargs)


def arrive_dropoff(
    db: Session, *, sms_encryption_key: str | None = None, **kwargs
) -> JobContext:
    ctx = _load(db, kwargs["task_id"])
    return _simple(
        db,
        to_status=DeliveryStatus.ARRIVING_DROPOFF,
        stamp="arriving_dropoff_at",
        sms=(
            ctx.quote.recipient_phone_e164,
            f"Project Delivery: your rider is arriving with package "
            f"{ctx.order.reference}. Please have your delivery PIN ready.",
        ),
        sms_encryption_key=sms_encryption_key,
        **kwargs,
    )


def _verify_code(
    db: Session,
    ctx: JobContext,
    *,
    code: str,
    purpose: str,
    stored_hash: str,
    attempts_attr: str,
    locked_attr: str,
    pepper: str,
    config: JobConfig,
    mismatch: type[CodeMismatch],
    now: datetime,
) -> None:
    if getattr(ctx.order, locked_attr) is not None:
        raise CodeLocked("Too many wrong attempts; contact support to unlock")
    if verify_code(
        code,
        stored_hash,
        purpose=purpose,
        order_reference=ctx.order.reference,
        pepper=pepper,
    ):
        return
    attempts = getattr(ctx.order, attempts_attr) + 1
    setattr(ctx.order, attempts_attr, attempts)
    if attempts >= config.code_max_attempts:
        setattr(ctx.order, locked_attr, now)
    db.flush()
    raise mismatch(
        f"Code does not match (attempt {attempts} of {config.code_max_attempts})"
    )


def confirm_pickup(
    db: Session,
    *,
    task_id: UUID,
    rider: RiderProfile,
    code: str,
    pepper: str,
    config: JobConfig,
    idempotency_key: str | None = None,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    now = now or datetime.now(UTC)
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    if _replay(db, ctx, idempotency_key, DeliveryStatus.PICKED_UP):
        return ctx
    _verify_code(
        db,
        ctx,
        code=code,
        purpose=PURPOSE_PICKUP_CODE,
        stored_hash=ctx.order.pickup_code_hash,
        attempts_attr="pickup_code_attempts",
        locked_attr="pickup_code_locked_at",
        pepper=pepper,
        config=config,
        mismatch=PickupCodeMismatch,
        now=now,
    )
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.PICKED_UP,
        rider=rider,
        idempotency_key=idempotency_key,
        metadata={"pickup_code_verified": True},
        now=now,
    )
    _sms(
        db,
        ctx,
        to=ctx.quote.sender_phone_e164,
        message=(
            f"Project Delivery: package {ctx.order.reference} has been "
            "picked up and is on its way."
        ),
        encryption_key=sms_encryption_key,
        now=now,
    )
    db.flush()
    return ctx


def complete_delivery(
    db: Session,
    *,
    task_id: UUID,
    rider: RiderProfile,
    pin: str | None,
    without_pin_reason: str | None,
    proof_photo_key: str | None,
    pepper: str,
    config: JobConfig,
    cod_collected_pesewas: int | None = None,
    cod_collection_method: str | None = None,
    cod_reference: str | None = None,
    idempotency_key: str | None = None,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    now = now or datetime.now(UTC)
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    if _replay(db, ctx, idempotency_key, DeliveryStatus.DELIVERED):
        return ctx
    if pin is not None:
        _verify_code(
            db,
            ctx,
            code=pin,
            purpose=PURPOSE_DELIVERY_PIN,
            stored_hash=ctx.order.delivery_pin_hash,
            attempts_attr="delivery_pin_attempts",
            locked_attr="delivery_pin_locked_at",
            pepper=pepper,
            config=config,
            mismatch=PinMismatch,
            now=now,
        )
        proof_type, reason = "PIN", None
    else:
        # D10: exception path only, never silent.
        if not (without_pin_reason and without_pin_reason.strip() and proof_photo_key):
            raise JobError(
                "Delivering without PIN requires a reason and a proof photo"
            )
        proof_type, reason = "WITHOUT_PIN", without_pin_reason.strip()
    if config.money is not None and ctx.order.payment_method in (
        "COD_CASH",
        "COD_MOMO",
    ):
        # Design §2: COD collected amount recorded first if COD.
        if ctx.order.payment_method == "COD_MOMO" and not \
                cod_collection_settled(db, ctx.order.id):
            error = JobError(
                "COD-MoMo payment is not confirmed yet; keep the parcel "
                "until Bachs confirms payment")
            error.code = "COD_PAYMENT_PENDING"
            error.status_code = 409
            raise error
        recorded = db.scalar(
            select(CodCollection.id).where(
                CodCollection.order_id == ctx.order.id
            )
        )
        if recorded is None:
            if cod_collected_pesewas is None:
                error = JobError(
                    "Record the COD collection before completing delivery"
                )
                error.code = "COD_COLLECTION_REQUIRED"
                error.status_code = 409
                raise error
            try:
                record_cod_collection(
                    db,
                    order=ctx.order,
                    quote=ctx.quote,
                    task=ctx.task,
                    rider=rider,
                    method=cod_collection_method
                    or (
                        "CASH"
                        if ctx.order.payment_method == "COD_CASH"
                        else "MOMO"
                    ),
                    collected_total_pesewas=cod_collected_pesewas,
                    reference=cod_reference,
                    config=config.money,
                    now=now,
                )
            except MoneyError as exc:
                raise _money_error(exc) from exc
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.DELIVERED,
        rider=rider,
        reason=reason,
        proof_type=proof_type,
        proof_photo_key=proof_photo_key,
        idempotency_key=idempotency_key,
        metadata={
            "proof_type": proof_type,
            "leave_at_door": ctx.quote.leave_at_door,
        },
        now=now,
    )
    if config.money is not None:
        try:
            settle_delivery_fee(
                db,
                order=ctx.order,
                quote=ctx.quote,
                task=ctx.task,
                rider=rider,
                config=config.money,
                now=now,
            )
        except MoneyError as exc:
            raise _money_error(exc) from exc
    for phone in {ctx.quote.sender_phone_e164, ctx.quote.recipient_phone_e164}:
        _sms(
            db,
            ctx,
            to=phone,
            message=f"Project Delivery: package {ctx.order.reference} has been delivered.",
            encryption_key=sms_encryption_key,
            now=now,
        )
    if config.web_push_enabled or config.fcm_enabled:
        # Sender account only (recipient has no account/subscription);
        # dedupe key + the _replay guard above keep this once-only.
        notify_sender_delivered(
            db,
            sender_user_id=ctx.order.customer_user_id,
            task_id=ctx.task.id,
            reference=ctx.order.reference,
            order_id=ctx.order.id,
            now=now,
            web=config.web_push_enabled,
            fcm=config.fcm_enabled,
        )
    db.flush()
    return ctx


def unable_to_deliver(
    db: Session,
    *,
    task_id: UUID,
    rider: RiderProfile,
    reason: str,
    contact_attempts: int,
    config: JobConfig,
    idempotency_key: str | None = None,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    now = now or datetime.now(UTC)
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    if _replay(db, ctx, idempotency_key, DeliveryStatus.UNABLE_TO_DELIVER):
        return ctx
    arrived = _aware(ctx.task.arriving_dropoff_at)
    waited = int((now - arrived).total_seconds()) if arrived else 0
    if waited < config.wait_free_minutes * 60:
        raise WaitNotElapsed(
            f"Rider must wait {config.wait_free_minutes} minutes at dropoff "
            f"before unable-to-deliver ({waited}s waited)"
        )
    if contact_attempts < 1:
        raise JobError("Log at least one contact attempt before unable-to-deliver")
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.UNABLE_TO_DELIVER,
        rider=rider,
        reason=reason,
        idempotency_key=idempotency_key,
        metadata={"wait_seconds": waited, "contact_attempts": contact_attempts},
        now=now,
    )
    ctx.task.unable_at = now
    _sms(
        db,
        ctx,
        to=ctx.quote.sender_phone_e164,
        message=(
            f"Project Delivery: we could not deliver package {ctx.order.reference}. "
            "Please choose return, written leave-at-door instruction, or redelivery."
        ),
        encryption_key=sms_encryption_key,
        now=now,
    )
    db.flush()
    return ctx


def request_return(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    """Sender instructs return after unable-to-deliver (design §2).

    The return fare itself is quoted/charged in slice 7; the pricing
    snapshot needed to compute it is already on the quote.
    """
    now = now or datetime.now(UTC)
    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id, CourierOrder.customer_user_id == sender.id
        )
    )
    if order is None:
        raise JobNotFound("Order not found")
    ctx = _load(db, order.delivery_task_id)
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.RETURNING,
        sender=sender,
        idempotency_key=idempotency_key,
        metadata={"return_requested_by": "SENDER"},
        now=now,
    )
    ctx.task.returning_at = now
    db.flush()
    return ctx


def return_complete(
    db: Session,
    *,
    task_id: UUID,
    rider: RiderProfile,
    code: str,
    proof_photo_key: str | None = None,
    pepper: str,
    config: JobConfig,
    idempotency_key: str | None = None,
    sms_encryption_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    """Return handed back to the sender, proven with the pickup code."""
    now = now or datetime.now(UTC)
    ctx = _load(db, task_id)
    _require_assigned(ctx, rider)
    if _replay(db, ctx, idempotency_key, DeliveryStatus.RETURNED):
        return ctx
    _verify_code(
        db,
        ctx,
        code=code,
        purpose=PURPOSE_PICKUP_CODE,
        stored_hash=ctx.order.pickup_code_hash,
        attempts_attr="pickup_code_attempts",
        locked_attr="pickup_code_locked_at",
        pepper=pepper,
        config=config,
        mismatch=PickupCodeMismatch,
        now=now,
    )
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.RETURNED,
        rider=rider,
        proof_type="RETURN_CODE",
        proof_photo_key=proof_photo_key,
        idempotency_key=idempotency_key,
        metadata={"return_code_verified": True},
        now=now,
    )
    if config.money is not None:
        try:
            # Doorstep refusal: sender owes outbound delivery + return
            # fare + wait fee; COD goods money was not collected and
            # the cash-COD fee is not charged (no collection happened).
            if ctx.quote.delivery_fee_payer == "RECIPIENT" and (
                ctx.order.payment_method != "MOMO_PREPAID"
            ):
                charge_fee(
                    db,
                    order=ctx.order,
                    task=ctx.task,
                    rider=rider,
                    kind="DELIVERY",
                    amount_pesewas=ctx.order.delivery_fee_pesewas,
                    rider_share_pesewas=(
                        ctx.quote.rider_earnings_estimate_pesewas
                    ),
                    idempotency_key=f"delivery-fee-charge:{ctx.order.id}",
                    config=config.money,
                    now=now,
                )
                # Slice 8: cover was in force during custody, so a
                # bought protection fee still earns into the reserve
                # (recipient-pays settle posts protection only).
                settle_delivery_fee(
                    db,
                    order=ctx.order,
                    quote=ctx.quote,
                    task=ctx.task,
                    rider=rider,
                    config=config.money,
                    include_cod_fee=False,
                    now=now,
                )
            else:
                settle_delivery_fee(
                    db,
                    order=ctx.order,
                    quote=ctx.quote,
                    task=ctx.task,
                    rider=rider,
                    config=config.money,
                    include_cod_fee=False,
                    now=now,
                )
            charge_wait_and_return_fees(
                db,
                order=ctx.order,
                quote=ctx.quote,
                task=ctx.task,
                rider=rider,
                config=config.money,
                now=now,
            )
        except MoneyError as exc:
            raise _money_error(exc) from exc
    _sms(
        db,
        ctx,
        to=ctx.quote.sender_phone_e164,
        message=f"Project Delivery: package {ctx.order.reference} has been returned to you.",
        encryption_key=sms_encryption_key,
        now=now,
    )
    db.flush()
    return ctx


def cancel_order(
    db: Session,
    *,
    order_id: UUID,
    sender: User,
    reason: str | None = None,
    config: JobConfig | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> JobContext:
    """Sender cancel pre-pickup; D2 fee recorded, then charged (slice 7).

    With a money config the recorded fee is charged from prepaid escrow
    or as a sender receivable, any prepaid remainder is auto-refunded,
    and unpaid intents are voided.
    """
    now = now or datetime.now(UTC)
    order = db.scalar(
        select(CourierOrder).where(
            CourierOrder.id == order_id, CourierOrder.customer_user_id == sender.id
        )
    )
    if order is None:
        raise JobNotFound("Order not found")
    ctx = _load(db, order.delivery_task_id)
    if _replay(db, ctx, idempotency_key, DeliveryStatus.CANCELLED_BY_SENDER):
        return ctx
    status = DeliveryStatus(ctx.task.status)
    if status not in PRE_PICKUP_STATUSES:
        raise JobError(
            "Orders cannot be cancelled after pickup; request a return instead"
        )
    # D2: free before assignment, flat fee once a rider is en route.
    if status in (DeliveryStatus.ASSIGNED, DeliveryStatus.ARRIVING_PICKUP):
        fee = int(ctx.quote.pricing_snapshot.get("cancel_fee_en_route_pesewas", 0))
    else:
        fee = 0
    # A live offer must not survive the cancellation.
    db.execute(
        update(DispatchOffer)
        .where(
            DispatchOffer.task_id == ctx.task.id,
            DispatchOffer.status == "OFFERED",
        )
        .values(status="CANCELLED", responded_at=now)
    )
    ctx = _transition(
        db,
        ctx,
        DeliveryStatus.CANCELLED_BY_SENDER,
        sender=sender,
        reason=reason,
        idempotency_key=idempotency_key,
        metadata={"cancel_fee_pesewas": fee, "cancel_stage": status.value},
        now=now,
    )
    ctx.order.cancel_fee_pesewas = fee
    ctx.order.cancel_fee_state = "RECORDED_UNPAID" if fee > 0 else "NONE"
    ctx.order.cancelled_at = now
    db.flush()
    if config is not None and config.money is not None:
        try:
            charge_cancel_fee(
                db, order=ctx.order, task=ctx.task, config=config.money, now=now
            )
            auto_refund_escrow_remainder(
                db,
                order=ctx.order,
                reason="Order cancelled by sender; prepaid remainder refunded",
                idempotency_key=f"cancel-refund:{ctx.order.id}",
                config=config.money,
                now=now,
            )
            void_open_intents(db, order=ctx.order, now=now)
        except MoneyError as exc:
            raise _money_error(exc) from exc
    db.flush()
    return ctx


def wait_deadline(ctx: JobContext, config: JobConfig) -> datetime | None:
    arrived = _aware(ctx.task.arriving_dropoff_at)
    if arrived is None:
        return None
    return arrived + timedelta(minutes=config.wait_free_minutes)
