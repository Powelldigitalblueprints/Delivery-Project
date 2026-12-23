"""Authenticated merchant onboarding and branch management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.phone_numbers import InvalidPhoneNumber, normalize_ghana_mobile_number
from app.modules.merchants.models import Merchant, MerchantBranch
from app.modules.merchants.schemas import (
    BranchCreate,
    BranchResponse,
    MerchantCreate,
    MerchantResponse,
    MerchantUpdate,
)

router = APIRouter(prefix="/merchants", tags=["merchants"])


def _phone(value: str) -> str:
    try:
        return normalize_ghana_mobile_number(value)
    except InvalidPhoneNumber as exc:
        raise HTTPException(status_code=422, detail="Enter a valid Ghana mobile number") from exc


def _owned_merchant(db: Session, user_id: UUID) -> Merchant:
    merchant = db.scalar(
        select(Merchant).where(Merchant.owner_user_id == user_id).order_by(Merchant.created_at.asc())
    )
    if merchant is None:
        raise HTTPException(status_code=404, detail="Merchant application not found")
    return merchant


@router.post("", response_model=MerchantResponse, status_code=status.HTTP_201_CREATED)
def create_merchant(
    payload: MerchantCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantResponse:
    db.scalar(select(User.id).where(User.id == current_user.id).with_for_update())
    existing = db.scalar(select(Merchant.id).where(Merchant.owner_user_id == current_user.id).limit(1))
    if existing is not None:
        raise HTTPException(status_code=409, detail="A merchant application already exists for this account")

    merchant = Merchant(
        owner_user_id=current_user.id,
        legal_name=payload.legal_name,
        display_name=payload.display_name,
        business_type=payload.business_type,
        registration_number=payload.registration_number,
        tax_identification_number=payload.tax_identification_number,
        contact_email=payload.contact_email,
        contact_phone_e164=_phone(payload.contact_phone),
        description=payload.description,
        status="PENDING",
    )
    db.add(merchant)
    db.flush()
    branch = MerchantBranch(
        merchant_id=merchant.id,
        name=payload.branch_name,
        address_line_1=payload.address_line_1,
        address_line_2=payload.address_line_2,
        area=payload.area,
        city=payload.city,
        region=payload.region,
        latitude=payload.latitude,
        longitude=payload.longitude,
        place_id=payload.place_id,
        opening_hours_note=payload.opening_hours_note,
    )
    db.add(branch)
    db.commit()
    db.refresh(merchant)
    return MerchantResponse.model_validate(merchant)


@router.get("/me", response_model=MerchantResponse)
def get_my_merchant(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantResponse:
    return MerchantResponse.model_validate(_owned_merchant(db, current_user.id))


@router.patch("/me", response_model=MerchantResponse)
def update_my_merchant(
    payload: MerchantUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantResponse:
    merchant = _owned_merchant(db, current_user.id)
    values = payload.model_dump(exclude_unset=True)
    if "contact_phone" in values:
        values["contact_phone_e164"] = _phone(values.pop("contact_phone"))
    for field, value in values.items():
        setattr(merchant, field, value)
    db.commit()
    db.refresh(merchant)
    return MerchantResponse.model_validate(merchant)


@router.get("/me/branches", response_model=list[BranchResponse])
def list_my_branches(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BranchResponse]:
    merchant = _owned_merchant(db, current_user.id)
    branches = db.scalars(
        select(MerchantBranch)
        .where(MerchantBranch.merchant_id == merchant.id, MerchantBranch.is_active.is_(True))
        .order_by(MerchantBranch.created_at.asc())
    ).all()
    return [BranchResponse.model_validate(branch) for branch in branches]


@router.post("/me/branches", response_model=BranchResponse, status_code=status.HTTP_201_CREATED)
def create_my_branch(
    payload: BranchCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BranchResponse:
    merchant = _owned_merchant(db, current_user.id)
    if merchant.status not in {"PENDING", "UNDER_REVIEW", "APPROVED"}:
        raise HTTPException(status_code=409, detail="Branches cannot be added to this merchant account")
    values = payload.model_dump(exclude={"contact_phone"})
    if payload.contact_phone is not None:
        values["contact_phone_e164"] = _phone(payload.contact_phone)
    branch = MerchantBranch(merchant_id=merchant.id, **values)
    db.add(branch)
    db.commit()
    db.refresh(branch)
    return BranchResponse.model_validate(branch)
