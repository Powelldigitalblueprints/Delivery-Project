"""Authenticated rider application, vehicle and document endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.phone_numbers import InvalidPhoneNumber, normalize_ghana_mobile_number
from app.modules.jobs.comms import rider_rating_aggregate
from app.modules.riders.models import RiderDocument, RiderProfile, RiderVehicle
from app.modules.riders.schemas import (
    RiderApplicationCreate,
    RiderDocumentCreate,
    RiderDocumentResponse,
    RiderProfileResponse,
    RiderVehicleCreate,
    RiderVehicleResponse,
)

router = APIRouter(prefix="/riders", tags=["riders"])


def _phone(value: str) -> str:
    try:
        return normalize_ghana_mobile_number(value)
    except InvalidPhoneNumber as exc:
        raise HTTPException(status_code=422, detail="Enter a valid Ghana mobile number") from exc


def _owned_rider(db: Session, user_id: UUID) -> RiderProfile:
    rider = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user_id))
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider application not found")
    return rider


@router.post(
    "/me/apply",
    response_model=RiderProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
def apply_as_rider(
    payload: RiderApplicationCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderProfileResponse:
    db.scalar(select(User.id).where(User.id == current_user.id).with_for_update())
    existing = db.scalar(
        select(RiderProfile.id).where(RiderProfile.user_id == current_user.id).limit(1)
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="A rider application already exists")
    rider = RiderProfile(
        user_id=current_user.id,
        first_name=payload.first_name,
        last_name=payload.last_name,
        date_of_birth=payload.date_of_birth,
        emergency_contact_name=payload.emergency_contact_name,
        emergency_contact_phone_e164=_phone(payload.emergency_contact_phone),
        status="PENDING",
    )
    db.add(rider)
    db.commit()
    db.refresh(rider)
    return RiderProfileResponse.model_validate(rider)


@router.get("/me", response_model=RiderProfileResponse)
def get_my_rider_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderProfileResponse:
    rider = _owned_rider(db, current_user.id)
    response = RiderProfileResponse.model_validate(rider)
    response.rating_average, response.rating_count = rider_rating_aggregate(
        db, rider.id
    )
    return response


@router.post(
    "/me/vehicles",
    response_model=RiderVehicleResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_my_vehicle(
    payload: RiderVehicleCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderVehicleResponse:
    rider = _owned_rider(db, current_user.id)
    if rider.status in {"REJECTED", "SUSPENDED"}:
        raise HTTPException(status_code=409, detail="Vehicle details cannot be changed for this rider account")
    vehicle = RiderVehicle(rider_id=rider.id, **payload.model_dump())
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)
    return RiderVehicleResponse.model_validate(vehicle)


@router.get("/me/vehicles", response_model=list[RiderVehicleResponse])
def list_my_vehicles(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RiderVehicleResponse]:
    rider = _owned_rider(db, current_user.id)
    vehicles = db.scalars(
        select(RiderVehicle)
        .where(RiderVehicle.rider_id == rider.id, RiderVehicle.is_active.is_(True))
        .order_by(RiderVehicle.created_at.asc())
    ).all()
    return [RiderVehicleResponse.model_validate(vehicle) for vehicle in vehicles]


@router.post(
    "/me/documents",
    response_model=RiderDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_my_document(
    payload: RiderDocumentCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RiderDocumentResponse:
    rider = _owned_rider(db, current_user.id)
    if rider.status in {"REJECTED", "SUSPENDED"}:
        raise HTTPException(status_code=409, detail="Documents cannot be submitted for this rider account")
    document = RiderDocument(rider_id=rider.id, **payload.model_dump())
    db.add(document)
    db.commit()
    db.refresh(document)
    return RiderDocumentResponse.model_validate(document)


@router.get("/me/documents", response_model=list[RiderDocumentResponse])
def list_my_documents(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RiderDocumentResponse]:
    rider = _owned_rider(db, current_user.id)
    documents = db.scalars(
        select(RiderDocument)
        .where(RiderDocument.rider_id == rider.id)
        .order_by(RiderDocument.created_at.desc())
    ).all()
    return [RiderDocumentResponse.model_validate(document) for document in documents]
