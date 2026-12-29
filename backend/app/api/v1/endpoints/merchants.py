"""Authenticated merchant onboarding and branch management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.courier.models import CourierOrder, CourierQuote
from app.modules.courier.pricing import PricingConfig
from app.modules.courier.schemas import CourierQuoteResponse
from app.modules.courier.service import CourierError, create_quote, quote_eta
from app.modules.identity.dependencies import get_current_user
from app.modules.identity.models import User
from app.modules.identity.phone_numbers import InvalidPhoneNumber, normalize_ghana_mobile_number
from app.modules.merchants.models import Merchant, MerchantBranch
from app.modules.merchants.schemas import (
    BranchCreate,
    BranchResponse,
    MerchantBulkQuoteItemResult,
    MerchantBulkQuoteRequest,
    MerchantBulkQuoteResponse,
    MerchantCreate,
    MerchantInvoiceRow,
    MerchantInvoicesResponse,
    MerchantInvoiceTotals,
    MerchantResponse,
    MerchantSettlementRow,
    MerchantSettlementsResponse,
    MerchantSettlementTotals,
    MerchantUpdate,
)
from app.modules.money.config import MoneyConfig
from app.modules.money.models import CodCollection
from app.modules.routing import distance_provider_from_settings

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


def _quote_response(quote: CourierQuote) -> CourierQuoteResponse:
    # Mirrors the courier endpoint's quote shape (same fields, same names).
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


@router.get("/me/settlements", response_model=MerchantSettlementsResponse)
def list_my_settlements(
    limit: int = Query(default=100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantSettlementsResponse:
    """COD settlement rows for the merchant's own orders.

    Orders have no merchant_id: ownership is
    CourierOrder.customer_user_id == merchant.owner_user_id. Rows are the
    CodCollection records joined to those orders; outstanding is goods
    cash collected but not yet remitted.
    """
    merchant = _owned_merchant(db, current_user.id)
    own = CourierOrder.customer_user_id == merchant.owner_user_id
    rows = db.execute(
        select(CodCollection, CourierOrder.reference)
        .join(CourierOrder, CodCollection.order_id == CourierOrder.id)
        .where(own)
        .order_by(CodCollection.collected_at.desc())
        .limit(limit)
    ).all()
    items = [
        MerchantSettlementRow(
            order_id=collection.order_id,
            reference=reference,
            method=collection.method,
            status=collection.status,
            expected_goods_pesewas=collection.expected_goods_pesewas,
            expected_total_pesewas=collection.expected_total_pesewas,
            collected_goods_pesewas=collection.collected_goods_pesewas,
            collected_total_pesewas=collection.collected_total_pesewas,
            remitted_pesewas=collection.remitted_pesewas,
            outstanding_pesewas=(
                collection.collected_goods_pesewas - collection.remitted_pesewas
            ),
            collected_at=collection.collected_at,
            remit_due_at=collection.remit_due_at,
        )
        for collection, reference in rows
    ]
    agg = db.execute(
        select(
            func.count(CodCollection.id),
            func.coalesce(func.sum(CodCollection.expected_goods_pesewas), 0),
            func.coalesce(func.sum(CodCollection.expected_total_pesewas), 0),
            func.coalesce(func.sum(CodCollection.collected_goods_pesewas), 0),
            func.coalesce(func.sum(CodCollection.collected_total_pesewas), 0),
            func.coalesce(func.sum(CodCollection.remitted_pesewas), 0),
        )
        .join(CourierOrder, CodCollection.order_id == CourierOrder.id)
        .where(own)
    ).one()
    totals = MerchantSettlementTotals(
        count=int(agg[0]),
        expected_goods_pesewas=int(agg[1]),
        expected_total_pesewas=int(agg[2]),
        collected_goods_pesewas=int(agg[3]),
        collected_total_pesewas=int(agg[4]),
        remitted_pesewas=int(agg[5]),
        outstanding_pesewas=int(agg[3]) - int(agg[5]),
    )
    return MerchantSettlementsResponse(items=items, totals=totals)


@router.get("/me/invoices", response_model=MerchantInvoicesResponse)
def list_my_invoices(
    limit: int = Query(default=100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantInvoicesResponse:
    """Derived per-order fee rows for the merchant's own orders.

    There is no invoice table: each row is derived from the order's own
    delivery/protection/COD fee fields and identified by the order
    reference — never an invented invoice number.
    """
    merchant = _owned_merchant(db, current_user.id)
    own = CourierOrder.customer_user_id == merchant.owner_user_id
    orders = db.scalars(
        select(CourierOrder).where(own).order_by(CourierOrder.created_at.desc()).limit(limit)
    ).all()
    items = [
        MerchantInvoiceRow(
            order_id=order.id,
            reference=order.reference,
            status=order.status,
            payment_method=order.payment_method,
            payment_state=order.payment_state,
            delivery_fee_pesewas=order.delivery_fee_pesewas,
            protection_fee_pesewas=order.protection_fee_pesewas,
            cod_fee_pesewas=order.cod_fee_pesewas,
            total_fees_pesewas=(
                order.delivery_fee_pesewas
                + order.protection_fee_pesewas
                + order.cod_fee_pesewas
            ),
            created_at=order.created_at,
        )
        for order in orders
    ]
    agg = db.execute(
        select(
            func.count(CourierOrder.id),
            func.coalesce(func.sum(CourierOrder.delivery_fee_pesewas), 0),
            func.coalesce(func.sum(CourierOrder.protection_fee_pesewas), 0),
            func.coalesce(func.sum(CourierOrder.cod_fee_pesewas), 0),
        ).where(own)
    ).one()
    totals = MerchantInvoiceTotals(
        count=int(agg[0]),
        delivery_fee_pesewas=int(agg[1]),
        protection_fee_pesewas=int(agg[2]),
        cod_fee_pesewas=int(agg[3]),
        total_fees_pesewas=int(agg[1]) + int(agg[2]) + int(agg[3]),
    )
    return MerchantInvoicesResponse(items=items, totals=totals)


@router.post("/me/bulk-quotes", response_model=MerchantBulkQuoteResponse)
def create_my_bulk_quotes(
    payload: MerchantBulkQuoteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MerchantBulkQuoteResponse:
    """Price up to 20 courier quote payloads for an approved merchant.

    Each item reuses courier create_quote in its own savepoint, so one
    bad line (invalid phone, COD over the cap, ...) returns a per-item
    error without losing the quotes that priced. Quotes only — nothing
    is booked or dispatched here.
    """
    merchant = _owned_merchant(db, current_user.id)
    if merchant.status != "APPROVED":
        raise HTTPException(
            status_code=403,
            detail="Bulk quotes are available to approved merchants only",
        )
    settings = get_settings()
    config = PricingConfig.from_settings(settings)
    money_config = MoneyConfig.from_settings(settings)
    results: list[MerchantBulkQuoteItemResult] = []
    for index, item in enumerate(payload.items):
        try:
            with db.begin_nested():
                quote = create_quote(
                    db,
                    customer=current_user,
                    payload=item,
                    config=config,
                    # Shared provider: cache + 1 req/s pacing mean
                    # bulk lines beyond the budget fall back to the
                    # labelled straight-line estimate, never burst.
                    distance_provider=distance_provider_from_settings(
                        settings, road_factor=config.road_factor
                    ),
                    money_config=money_config,
                )
                result = MerchantBulkQuoteItemResult(
                    index=index, ok=True, quote=_quote_response(quote)
                )
        except CourierError as error:
            result = MerchantBulkQuoteItemResult(
                index=index, ok=False, error_code=error.code, error_detail=str(error)
            )
        results.append(result)
    db.commit()
    quoted = sum(1 for result in results if result.ok)
    return MerchantBulkQuoteResponse(
        items=results, quoted_count=quoted, failed_count=len(results) - quoted
    )
