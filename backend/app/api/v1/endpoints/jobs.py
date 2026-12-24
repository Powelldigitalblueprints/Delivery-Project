"""Rider job flow + sender cancel/return endpoints (design §6, slice 5).

Assigned-rider-only; full addresses/phones are revealed only here,
after assignment, and every reveal is logged (D7). Errors carry a
stable machine code plus detail; code-attempt errors commit their
counted attempt before the error is returned.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.jobs.schemas import (
    CancelOrder,
    CancelResponse,
    CodeConfirm,
    CompleteDelivery,
    JobParty,
    JobResponse,
    UnableToDeliver,
)
from app.modules.jobs.service import (
    JobConfig,
    JobContext,
    JobError,
    arrive_dropoff,
    arrive_pickup,
    cancel_order,
    complete_delivery,
    confirm_pickup,
    depart,
    get_current_job,
    get_job,
    request_return,
    return_complete,
    unable_to_deliver,
)
from app.modules.money.models import CodCollection
from app.modules.riders.models import RiderProfile

router = APIRouter(tags=["jobs"])


def _config() -> JobConfig:
    return JobConfig.from_settings(get_settings())


def _pepper() -> str:
    settings = get_settings()
    pepper = settings.delivery_code_pepper or settings.otp_pepper
    if not pepper:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "CODE_PEPPER_NOT_CONFIGURED",
                "detail": "Delivery codes are temporarily unavailable",
            },
        )
    return pepper


def _owned_rider(db: Session, user_id: UUID) -> RiderProfile:
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user_id))
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider application not found")
    return rider


def _raise(db: Session, error: JobError) -> HTTPException:
    if error.persist_changes:
        db.commit()
    else:
        db.rollback()
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def _job_response(db: Session, ctx: JobContext) -> JobResponse:
    quote, order, task = ctx.quote, ctx.order, ctx.task
    collection = db.scalar(
        select(CodCollection).where(CodCollection.order_id == order.id)
    )
    return JobResponse(
        task_id=task.id,
        order_id=order.id,
        reference=order.reference,
        status=task.status,
        proof_type=task.proof_type,
        payment_method=order.payment_method,
        payment_state=order.payment_state,
        delivery_fee_pesewas=order.delivery_fee_pesewas,
        cod_amount_pesewas=order.cod_amount_pesewas,
        cod_fee_pesewas=order.cod_fee_pesewas,
        total_collectable_pesewas=order.total_collectable_pesewas,
        currency=order.currency,
        package_category=quote.package_category,
        package_description=quote.package_description,
        package_weight_kg=float(quote.package_weight_kg),
        package_size_band=quote.package_size_band,
        package_fragile=quote.package_fragile,
        leave_at_door=quote.leave_at_door,
        leave_at_door_instruction=quote.leave_at_door_instruction,
        sender=JobParty(
            name=quote.sender_name,
            phone_e164=quote.sender_phone_e164,
            address_text=quote.pickup_address_text,
            area=quote.pickup_area,
            city=quote.pickup_city,
            landmark=quote.pickup_landmark,
            ghana_post_gps=quote.pickup_ghana_post_gps,
            latitude=float(quote.pickup_latitude),
            longitude=float(quote.pickup_longitude),
        ),
        recipient=JobParty(
            name=quote.recipient_name,
            phone_e164=quote.recipient_phone_e164,
            address_text=quote.dropoff_address_text,
            area=quote.dropoff_area,
            city=quote.dropoff_city,
            landmark=quote.dropoff_landmark,
            ghana_post_gps=quote.dropoff_ghana_post_gps,
            latitude=float(quote.dropoff_latitude),
            longitude=float(quote.dropoff_longitude),
        ),
        cancel_fee_pesewas=order.cancel_fee_pesewas,
        cancel_fee_state=order.cancel_fee_state,
        assigned_at=task.assigned_at,
        picked_up_at=task.picked_up_at,
        delivered_at=task.delivered_at,
        pickup_code_attempts=order.pickup_code_attempts,
        delivery_pin_attempts=order.delivery_pin_attempts,
        pickup_code_locked_at=order.pickup_code_locked_at,
        delivery_pin_locked_at=order.delivery_pin_locked_at,
        code_max_attempts=_config().code_max_attempts,
        arriving_pickup_at=task.arriving_pickup_at,
        arriving_dropoff_at=task.arriving_dropoff_at,
        unable_at=task.unable_at,
        returning_at=task.returning_at,
        returned_at=task.returned_at,
        cod_collection_status=collection.status if collection else None,
        cod_collected_pesewas=(
            collection.collected_total_pesewas if collection else None
        ),
        cod_outstanding_pesewas=(
            max(
                0,
                collection.collected_goods_pesewas
                - collection.remitted_pesewas,
            )
            if collection
            else None
        ),
    )


def _run(db: Session, fn, **kwargs) -> JobResponse:
    try:
        ctx = fn(db, **kwargs)
    except JobError as error:
        raise _raise(db, error) from error
    db.commit()
    db.refresh(ctx.task)
    db.refresh(ctx.order)
    return _job_response(db, ctx)


@router.get("/riders/me/current-job", response_model=JobResponse)
def get_my_current_job(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    """F3 gap closed: recover the active job after an app restart."""
    rider = _owned_rider(db, current_user.id)
    return _run(db, get_current_job, rider=rider)


@router.get("/deliveries/{task_id}/job", response_model=JobResponse)
def get_my_job(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(db, get_job, task_id=task_id, rider=rider)


@router.post("/deliveries/{task_id}/arrive-pickup", response_model=JobResponse)
def post_arrive_pickup(
    task_id: UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db, arrive_pickup, task_id=task_id, rider=rider, idempotency_key=idempotency_key
    )


@router.post("/deliveries/{task_id}/confirm-pickup", response_model=JobResponse)
def post_confirm_pickup(
    task_id: UUID,
    payload: CodeConfirm,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db,
        confirm_pickup,
        task_id=task_id,
        rider=rider,
        code=payload.code,
        pepper=_pepper(),
        config=_config(),
        idempotency_key=idempotency_key,
        sms_encryption_key=get_settings().notification_encryption_key,
    )


@router.post("/deliveries/{task_id}/depart", response_model=JobResponse)
def post_depart(
    task_id: UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(db, depart, task_id=task_id, rider=rider, idempotency_key=idempotency_key)


@router.post("/deliveries/{task_id}/arrive-dropoff", response_model=JobResponse)
def post_arrive_dropoff(
    task_id: UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db,
        arrive_dropoff,
        task_id=task_id,
        rider=rider,
        idempotency_key=idempotency_key,
        sms_encryption_key=get_settings().notification_encryption_key,
    )


@router.post("/deliveries/{task_id}/complete", response_model=JobResponse)
def post_complete(
    task_id: UUID,
    payload: CompleteDelivery,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db,
        complete_delivery,
        task_id=task_id,
        rider=rider,
        pin=payload.pin,
        without_pin_reason=payload.without_pin_reason,
        proof_photo_key=payload.proof_photo_key,
        cod_collected_pesewas=payload.cod_collected_pesewas,
        cod_collection_method=payload.cod_collection_method,
        cod_reference=payload.cod_reference,
        pepper=_pepper(),
        config=_config(),
        idempotency_key=idempotency_key,
        sms_encryption_key=get_settings().notification_encryption_key,
    )


@router.post("/deliveries/{task_id}/unable-to-deliver", response_model=JobResponse)
def post_unable_to_deliver(
    task_id: UUID,
    payload: UnableToDeliver,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db,
        unable_to_deliver,
        task_id=task_id,
        rider=rider,
        reason=payload.reason,
        contact_attempts=payload.contact_attempts,
        config=_config(),
        idempotency_key=idempotency_key,
        sms_encryption_key=get_settings().notification_encryption_key,
    )


@router.post("/deliveries/{task_id}/return-complete", response_model=JobResponse)
def post_return_complete(
    task_id: UUID,
    payload: CodeConfirm,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    rider = _owned_rider(db, current_user.id)
    return _run(
        db,
        return_complete,
        task_id=task_id,
        rider=rider,
        code=payload.code,
        pepper=_pepper(),
        config=_config(),
        idempotency_key=idempotency_key,
        sms_encryption_key=get_settings().notification_encryption_key,
    )


@router.post("/courier/orders/{order_id}/cancel", response_model=CancelResponse)
def post_cancel_order(
    order_id: UUID,
    payload: CancelOrder,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CancelResponse:
    try:
        ctx = cancel_order(
            db,
            order_id=order_id,
            sender=current_user,
            reason=payload.reason,
            config=_config(),
            idempotency_key=idempotency_key,
        )
    except JobError as error:
        raise _raise(db, error) from error
    db.commit()
    db.refresh(ctx.order)
    return CancelResponse(
        order_id=ctx.order.id,
        reference=ctx.order.reference,
        status=ctx.task.status,
        cancel_fee_pesewas=ctx.order.cancel_fee_pesewas,
        cancel_fee_state=ctx.order.cancel_fee_state,
    )


@router.post("/courier/orders/{order_id}/request-return", response_model=CancelResponse)
def post_request_return(
    order_id: UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CancelResponse:
    try:
        ctx = request_return(
            db, order_id=order_id, sender=current_user, idempotency_key=idempotency_key
        )
    except JobError as error:
        raise _raise(db, error) from error
    db.commit()
    db.refresh(ctx.order)
    return CancelResponse(
        order_id=ctx.order.id,
        reference=ctx.order.reference,
        status=ctx.task.status,
        cancel_fee_pesewas=ctx.order.cancel_fee_pesewas,
        cancel_fee_state=ctx.order.cancel_fee_state,
    )
