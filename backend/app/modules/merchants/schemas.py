"""Merchant onboarding and branch API schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.courier.schemas import CourierQuoteCreate, CourierQuoteResponse


class MerchantCreate(BaseModel):
    legal_name: str = Field(min_length=2, max_length=180)
    display_name: str = Field(min_length=2, max_length=120)
    business_type: str = Field(min_length=2, max_length=40)
    registration_number: str | None = Field(default=None, max_length=100)
    tax_identification_number: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str = Field(min_length=7, max_length=30)
    description: str | None = Field(default=None, max_length=4000)
    branch_name: str = Field(min_length=2, max_length=120)
    address_line_1: str = Field(min_length=3, max_length=240)
    address_line_2: str | None = Field(default=None, max_length=240)
    area: str = Field(min_length=2, max_length=120)
    city: str = Field(min_length=2, max_length=120)
    region: str = Field(default="Greater Accra", min_length=2, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    place_id: str | None = Field(default=None, max_length=255)
    opening_hours_note: str | None = Field(default=None, max_length=500)

    @field_validator(
        "legal_name", "display_name", "business_type", "registration_number",
        "tax_identification_number", "description", "branch_name", "address_line_1",
        "address_line_2", "area", "city", "region", "place_id", "opening_hours_note",
    )
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("contact_phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def paired_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together")
        return self


class MerchantUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, min_length=7, max_length=30)
    description: str | None = Field(default=None, max_length=4000)

    @field_validator("display_name", "description")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("contact_phone")
    @classmethod
    def clean_phone(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("Contact phone cannot be null")
        return value.strip()


class BranchCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    contact_phone: str | None = Field(default=None, min_length=7, max_length=30)
    address_line_1: str = Field(min_length=3, max_length=240)
    address_line_2: str | None = Field(default=None, max_length=240)
    area: str = Field(min_length=2, max_length=120)
    city: str = Field(min_length=2, max_length=120)
    region: str = Field(default="Greater Accra", min_length=2, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    place_id: str | None = Field(default=None, max_length=255)
    opening_hours_note: str | None = Field(default=None, max_length=500)

    @field_validator("name", "address_line_1", "address_line_2", "area", "city", "region", "place_id", "opening_hours_note")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @model_validator(mode="after")
    def paired_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together")
        return self


class MerchantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_user_id: UUID
    legal_name: str
    display_name: str
    business_type: str
    registration_number: str | None
    tax_identification_number: str | None
    contact_email: str | None
    contact_phone_e164: str
    description: str | None
    status: str
    rejection_reason: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BranchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    merchant_id: UUID
    name: str
    contact_phone_e164: str | None
    address_line_1: str
    address_line_2: str | None
    area: str
    city: str
    region: str
    country_code: str
    latitude: float | None
    longitude: float | None
    place_id: str | None
    opening_hours_note: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


# --- Settlements / derived invoices / bulk quotes ---------------------------
# Orders carry no merchant_id: a merchant's orders are the courier orders
# whose customer_user_id is the merchant's owner_user_id. Settlement rows
# come from CodCollection (expected/collected/remitted, integer pesewas);
# invoice rows are DERIVED from the order's own fee fields at read time —
# there is no invoice table and no invented invoice number, the order
# reference is the row identity.


class MerchantSettlementRow(BaseModel):
    order_id: UUID
    reference: str
    method: str
    status: str
    expected_goods_pesewas: int
    expected_total_pesewas: int
    collected_goods_pesewas: int
    collected_total_pesewas: int
    remitted_pesewas: int
    # Goods cash collected but not yet remitted to the merchant side.
    outstanding_pesewas: int
    collected_at: datetime
    remit_due_at: datetime | None


class MerchantSettlementTotals(BaseModel):
    count: int
    expected_goods_pesewas: int
    expected_total_pesewas: int
    collected_goods_pesewas: int
    collected_total_pesewas: int
    remitted_pesewas: int
    outstanding_pesewas: int


class MerchantSettlementsResponse(BaseModel):
    currency: str = "GHS"
    items: list[MerchantSettlementRow]
    # Totals cover ALL of the merchant's COD collections, even when
    # ``items`` is truncated by the limit parameter.
    totals: MerchantSettlementTotals


class MerchantInvoiceRow(BaseModel):
    order_id: UUID
    # Order reference — deliberately not an invented invoice number.
    reference: str
    status: str
    payment_method: str
    payment_state: str
    delivery_fee_pesewas: int
    protection_fee_pesewas: int
    cod_fee_pesewas: int
    total_fees_pesewas: int
    created_at: datetime


class MerchantInvoiceTotals(BaseModel):
    count: int
    delivery_fee_pesewas: int
    protection_fee_pesewas: int
    cod_fee_pesewas: int
    total_fees_pesewas: int


class MerchantInvoicesResponse(BaseModel):
    currency: str = "GHS"
    # True: rows are derived from order records at read time, not issued
    # tax invoices. Clients must label them as such.
    derived: bool = True
    items: list[MerchantInvoiceRow]
    totals: MerchantInvoiceTotals


MAX_BULK_QUOTES = 20


class MerchantBulkQuoteRequest(BaseModel):
    items: list[CourierQuoteCreate] = Field(min_length=1, max_length=MAX_BULK_QUOTES)


class MerchantBulkQuoteItemResult(BaseModel):
    index: int
    ok: bool
    quote: CourierQuoteResponse | None = None
    error_code: str | None = None
    error_detail: str | None = None


class MerchantBulkQuoteResponse(BaseModel):
    items: list[MerchantBulkQuoteItemResult]
    quoted_count: int
    failed_count: int
