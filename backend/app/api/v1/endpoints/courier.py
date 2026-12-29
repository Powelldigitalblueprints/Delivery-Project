"""Courier quote + confirm endpoints (design §6, slice 3).

Owner-scoped like the existing modules. Errors carry a stable machine
code plus detail, per design §6 for this module.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import (
    CodeReissueResponse,
    CourierOrderConfirm,
    CourierOrderResponse,
    CourierQuoteCreate,
    CourierQuoteResponse,
)
from app.modules.courier.service import (
    CourierError,
    confirm_order,
    create_quote,
    get_owned_order,
    list_owned_orders,
    quote_eta,
    reissue_codes,
)
from app.modules.deliveries.models import DeliveryTask
from app.modules.dispatch.service import DispatchConfig, ensure_offer
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.money.config import MoneyConfig
from app.modules.routing import distance_provider_from_settings
from app.modules.tracking.service import TrackingConfig

router = APIRouter(prefix="/courier", tags=["courier"])


def _raise(error: CourierError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def _quote_response(quote: CourierQuote) -> CourierQuoteResponse:
    eta_minutes, eta_source = quote_eta(quote)
    return CourierQuoteResponse(
        id=quote.id,
        status=quote.status,
        distance_m=quote.distance_m,
        straight_line_m=quote.straight_line_m,
        distance_source=quote.distance_source,
        eta_minutes=eta_minutes,
        eta_source=eta_source,
        delivery_fee_pesewas=quote.delivery_fee_pesewas,
        rider_earnings_estimate_pesewas=quote.rider_earnings_estimate_pesewas,
        cod_amount_pesewas=quote.cod_amount_pesewas,
        cod_fee_pesewas=quote.cod_fee_pesewas,
        protection_selected=quote.protection_selected,
        protection_fee_pesewas=quote.protection_fee_pesewas,
        total_collectable_pesewas=quote.total_collectable_pesewas,
        currency=quote.currency,
        payment_method=quote.payment_method,
        delivery_fee_payer=quote.delivery_fee_payer,
        pricing_snapshot=quote.pricing_snapshot,
        quoted_at=quote.quoted_at,
        expires_at=quote.expires_at,
    )


def _order_response(
    order: CourierOrder,
    quote: CourierQuote,
    *,
    pickup_code: str | None = None,
    delivery_pin: str | None = None,
    tracking_token: str | None = None,
    tracking_url: str | None = None,
) -> CourierOrderResponse:
    return CourierOrderResponse(
        id=order.id,
        reference=order.reference,
        quote_id=order.quote_id,
        delivery_task_id=order.delivery_task_id,
        status=order.status,
        payment_method=order.payment_method,
        payment_state=order.payment_state,
        delivery_fee_pesewas=order.delivery_fee_pesewas,
        cod_amount_pesewas=order.cod_amount_pesewas,
        cod_fee_pesewas=order.cod_fee_pesewas,
        protection_selected=order.protection_selected,
        protection_fee_pesewas=order.protection_fee_pesewas,
        total_collectable_pesewas=order.total_collectable_pesewas,
        currency=order.currency,
        leave_at_door=quote.leave_at_door,
        pin_sms_enqueued=order.pin_sms_enqueued,
        pickup_code=pickup_code,
        delivery_pin=delivery_pin,
        tracking_token=tracking_token,
        tracking_url=tracking_url,
        confirmed_at=order.confirmed_at,
        created_at=order.created_at,
        codes_reissue_count=order.codes_reissue_count,
    )


@router.post(
    "/quotes",
    response_model=CourierQuoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_courier_quote(
    payload: CourierQuoteCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CourierQuoteResponse:
    settings = get_settings()
    config = PricingConfig.from_settings(settings)
    try:
        quote = create_quote(
            db,
            customer=current_user,
            payload=payload,
            config=config,
            # OSRM when ROUTING_PROVIDER=osrm, else the labelled
            # straight-line fallback (fail-closed default).
            distance_provider=distance_provider_from_settings(
                settings, road_factor=config.road_factor
            ),
            money_config=MoneyConfig.from_settings(settings),
        )
    except CourierError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    db.refresh(quote)
    return _quote_response(quote)


@router.post(
    "/orders",
    response_model=CourierOrderResponse,
    status_code=status.HTTP_201_CREATED,
)
def confirm_courier_order(
    payload: CourierOrderConfirm,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CourierOrderResponse:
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
    try:
        result = confirm_order(
            db,
            customer=current_user,
            quote_id=payload.quote_id,
            pepper=pepper,
            sms_encryption_key=settings.notification_encryption_key,
            idempotency_key=idempotency_key,
            tracking_config=TrackingConfig.from_settings(settings),
        )
    except CourierError as error:
        db.rollback()
        raise _raise(error) from error
    # Offer immediately on confirm; don't wait for the sweep tick.
    # Idempotent, so idempotent-confirm replays are safe too.
    task = db.get(DeliveryTask, result.order.delivery_task_id)
    if task is not None and task.status == "SEARCHING":
        try:
            with db.begin_nested():
                ensure_offer(
                    db, task, config=DispatchConfig.from_settings(settings)
                )
        except Exception:  # noqa: BLE001 - sweep retries; booking stands
            pass
    db.commit()
    db.refresh(result.order)
    return _order_response(
        result.order,
        result.quote,
        pickup_code=result.pickup_code,
        delivery_pin=result.delivery_pin,
        tracking_token=result.tracking_token,
        tracking_url=result.tracking_url,
    )


@router.get("/orders", response_model=list[CourierOrderResponse])
def list_courier_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CourierOrderResponse]:
    return [
        _order_response(order, quote)
        for order, quote in list_owned_orders(db, customer=current_user)
    ]


@router.get("/orders/{order_id}", response_model=CourierOrderResponse)
def get_courier_order(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CourierOrderResponse:
    try:
        order, quote = get_owned_order(db, customer=current_user, order_id=order_id)
    except CourierError as error:
        raise _raise(error) from error
    return _order_response(order, quote)


@router.post(
    "/orders/{order_id}/reissue-codes", response_model=CodeReissueResponse
)
def reissue_order_codes(
    order_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CodeReissueResponse:
    """Sender-only: new pickup code + delivery PIN, shown once.

    Old codes stop working immediately; recipient is SMS'd the new PIN
    when SMS is configured. Rate-limited per order in the service.
    """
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
    try:
        result = reissue_codes(
            db,
            customer=current_user,
            order_id=order_id,
            pepper=pepper,
            sms_encryption_key=settings.notification_encryption_key,
            max_reissues=settings.courier_code_reissue_max,
            cooldown_seconds=settings.courier_code_reissue_cooldown_seconds,
        )
    except CourierError as error:
        db.rollback()
        raise _raise(error) from error
    db.commit()
    return CodeReissueResponse(
        order_id=result.order.id,
        reference=result.order.reference,
        pickup_code=result.pickup_code,
        delivery_pin=result.delivery_pin,
        codes_reissue_count=result.order.codes_reissue_count,
        reissues_remaining=result.reissues_remaining,
        pin_sms_enqueued=result.pin_sms_enqueued,
    )
