"""Rider availability/location and dispatch offer endpoints (slice 4).

Scope is offer accept/decline plus availability/location only; the rider
job flow after accept is slice 5. Errors carry a stable machine code
plus detail, per design §6. Errors flagged ``persist_changes`` commit
their expiry/cascade side effects before the 409 is returned.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.deliveries.models import DeliveryTask
from app.modules.dispatch.models import DispatchOffer, RiderAvailability
from app.modules.dispatch.schemas import (
    AvailabilityResponse,
    AvailabilityUpdate,
    LocationUpdate,
    OfferDecline,
    OfferResponse,
)
from app.modules.dispatch.service import (
    DispatchConfig,
    DispatchError,
    accept_offer,
    current_offer_for_rider,
    decline_offer,
    record_location,
    set_availability,
)
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.riders.models import RiderProfile

router = APIRouter(tags=["dispatch"])


def _config() -> DispatchConfig:
    return DispatchConfig.from_settings(get_settings())


def _owned_rider(db: Session, user_id: UUID) -> RiderProfile:
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user_id))
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider application not found")
    return rider


def _raise(db: Session, error: DispatchError) -> HTTPException:
    if error.persist_changes:
        db.commit()
    else:
        db.rollback()
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "detail": str(error)},
    )


def _availability_response(availability: RiderAvailability) -> AvailabilityResponse:
    return AvailabilityResponse(
        rider_id=availability.rider_id,
        is_online=availability.is_online,
        online_since=availability.online_since,
        last_latitude=(
            float(availability.last_latitude)
            if availability.last_latitude is not None
            else None
        ),
        last_longitude=(
            float(availability.last_longitude)
            if availability.last_longitude is not None
            else None
        ),
        last_location_at=availability.last_location_at,
    )


def _offer_response(db: Session, offer: DispatchOffer) -> OfferResponse:
    task = db.get(DeliveryTask, offer.task_id)
    quote = None
    if task is not None and task.source_type == "COURIER" and task.source_id:
        order = db.get(CourierOrder, task.source_id)
        if order is not None:
            quote = db.get(CourierQuote, order.quote_id)
    return OfferResponse(
        id=offer.id,
        task_id=offer.task_id,
        status=offer.status,
        ring_m=offer.ring_m,
        distance_to_pickup_m=offer.distance_m,
        pickup_area=quote.pickup_area if quote else None,
        dropoff_area=quote.dropoff_area if quote else None,
        trip_distance_m=quote.distance_m if quote else None,
        delivery_fee_pesewas=quote.delivery_fee_pesewas if quote else None,
        rider_earnings_estimate_pesewas=(
            quote.rider_earnings_estimate_pesewas if quote else None
        ),
        cod_amount_pesewas=quote.cod_amount_pesewas if quote else None,
        currency=quote.currency if quote else "GHS",
        offered_at=offer.offered_at,
        expires_at=offer.expires_at,
    )


@router.put("/riders/me/availability", response_model=AvailabilityResponse)
def update_my_availability(
    payload: AvailabilityUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AvailabilityResponse:
    rider = _owned_rider(db, current_user.id)
    availability = set_availability(
        db, rider=rider, is_online=payload.is_online, config=_config()
    )
    db.commit()
    db.refresh(availability)
    return _availability_response(availability)


@router.post("/riders/me/location", response_model=AvailabilityResponse)
def record_my_location(
    payload: LocationUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AvailabilityResponse:
    rider = _owned_rider(db, current_user.id)
    availability = record_location(
        db,
        rider=rider,
        latitude=payload.latitude,
        longitude=payload.longitude,
        accuracy_m=payload.accuracy_m,
        config=_config(),
    )
    db.commit()
    db.refresh(availability)
    return _availability_response(availability)


@router.get("/riders/me/offers", response_model=list[OfferResponse])
def list_my_offers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OfferResponse]:
    rider = _owned_rider(db, current_user.id)
    offer = current_offer_for_rider(db, rider=rider, config=_config())
    db.commit()
    return [_offer_response(db, offer)] if offer is not None else []


@router.post("/dispatch/offers/{offer_id}/accept", response_model=OfferResponse)
def accept_my_offer(
    offer_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OfferResponse:
    rider = _owned_rider(db, current_user.id)
    try:
        offer, _task = accept_offer(
            db,
            offer_id=offer_id,
            rider=rider,
            config=_config(),
            sms_encryption_key=get_settings().notification_encryption_key,
        )
    except DispatchError as error:
        raise _raise(db, error) from error
    db.commit()
    db.refresh(offer)
    return _offer_response(db, offer)


@router.post("/dispatch/offers/{offer_id}/decline", response_model=OfferResponse)
def decline_my_offer(
    offer_id: UUID,
    payload: OfferDecline,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OfferResponse:
    rider = _owned_rider(db, current_user.id)
    try:
        offer, _next_offer = decline_offer(
            db,
            offer_id=offer_id,
            rider=rider,
            reason=payload.reason,
            config=_config(),
        )
    except DispatchError as error:
        raise _raise(db, error) from error
    db.commit()
    db.refresh(offer)
    return _offer_response(db, offer)
