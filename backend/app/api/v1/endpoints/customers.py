"""Authenticated customer profile and saved address endpoints."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.customers.models import Address, CustomerProfile
from app.modules.customers.schemas import (
    AddressCreate,
    AddressResponse,
    AddressUpdate,
    CustomerProfileResponse,
    CustomerProfileUpdate,
)
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.phone_numbers import InvalidPhoneNumber, normalize_ghana_mobile_number

router = APIRouter(prefix="/customers", tags=["customers"])


def _normalize_phone(value: str) -> str:
    try:
        return normalize_ghana_mobile_number(value)
    except InvalidPhoneNumber as exc:
        raise HTTPException(status_code=422, detail="Enter a valid Ghana mobile number") from exc


def _lock_customer(db: Session, user_id: UUID) -> None:
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())


def _get_owned_address(db: Session, user_id: UUID, address_id: UUID) -> Address:
    address = db.scalar(
        select(Address).where(
            Address.id == address_id,
            Address.user_id == user_id,
            Address.is_active.is_(True),
        )
    )
    if address is None:
        raise HTTPException(status_code=404, detail="Address not found")
    return address


@router.get("/me", response_model=CustomerProfileResponse)
def get_customer_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerProfileResponse:
    profile = db.get(CustomerProfile, current_user.id)
    if profile is None:
        profile = CustomerProfile(user_id=current_user.id)
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return CustomerProfileResponse.model_validate(profile)


@router.patch("/me", response_model=CustomerProfileResponse)
def update_customer_profile(
    payload: CustomerProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CustomerProfileResponse:
    profile = db.get(CustomerProfile, current_user.id)
    if profile is None:
        profile = CustomerProfile(user_id=current_user.id)
        db.add(profile)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return CustomerProfileResponse.model_validate(profile)


@router.get("/me/addresses", response_model=list[AddressResponse])
def list_customer_addresses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AddressResponse]:
    addresses = db.scalars(
        select(Address)
        .where(Address.user_id == current_user.id, Address.is_active.is_(True))
        .order_by(Address.is_default.desc(), Address.created_at.desc())
    ).all()
    return [AddressResponse.model_validate(address) for address in addresses]


@router.post(
    "/me/addresses",
    response_model=AddressResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_customer_address(
    payload: AddressCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressResponse:
    _lock_customer(db, current_user.id)
    values = payload.model_dump(exclude={"recipient_phone"})
    values["recipient_phone_e164"] = _normalize_phone(payload.recipient_phone)
    has_active_address = db.scalar(
        select(Address.id).where(
            Address.user_id == current_user.id,
            Address.is_active.is_(True),
        ).limit(1)
    )
    if payload.is_default or has_active_address is None:
        db.execute(
            update(Address)
            .where(Address.user_id == current_user.id, Address.is_active.is_(True))
            .values(is_default=False)
        )
        values["is_default"] = True
    address = Address(user_id=current_user.id, **values)
    db.add(address)
    db.commit()
    db.refresh(address)
    return AddressResponse.model_validate(address)


@router.patch("/me/addresses/{address_id}", response_model=AddressResponse)
def update_customer_address(
    address_id: UUID,
    payload: AddressUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressResponse:
    _lock_customer(db, current_user.id)
    address = _get_owned_address(db, current_user.id, address_id)
    values = payload.model_dump(exclude_unset=True)
    if "recipient_phone" in values:
        values["recipient_phone_e164"] = _normalize_phone(values.pop("recipient_phone"))
    if values.get("is_default") is True:
        db.execute(
            update(Address)
            .where(
                Address.user_id == current_user.id,
                Address.is_active.is_(True),
                Address.id != address.id,
            )
            .values(is_default=False)
        )
    for field, value in values.items():
        setattr(address, field, value)
    db.commit()
    db.refresh(address)
    return AddressResponse.model_validate(address)


@router.delete("/me/addresses/{address_id}", response_model=AddressResponse)
def delete_customer_address(
    address_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressResponse:
    _lock_customer(db, current_user.id)
    address = _get_owned_address(db, current_user.id, address_id)
    was_default = address.is_default
    address.is_active = False
    address.is_default = False
    if was_default:
        replacement = db.scalar(
            select(Address)
            .where(Address.user_id == current_user.id, Address.is_active.is_(True), Address.id != address.id)
            .order_by(Address.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if replacement is not None:
            replacement.is_default = True
    address.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(address)
    return AddressResponse.model_validate(address)
