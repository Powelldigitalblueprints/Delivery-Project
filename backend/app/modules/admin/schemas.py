"""Administrator review, customer-list and report response schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.modules.merchants.schemas import MerchantResponse
from app.modules.riders.schemas import RiderProfileResponse


class ReviewDecisionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class AdminRiderResponse(RiderProfileResponse):
    reviewed_by: UUID | None
    # Slice 8: dispatch/custody effects, set only on rider suspension.
    suspension_effects: dict | None = None


class AdminMerchantResponse(MerchantResponse):
    reviewed_by: UUID | None


class AdminCustomerResponse(BaseModel):
    """One registered user with courier-order aggregates (admin list).

    ``order_count``/``delivered_count``/``last_order_at`` derive from
    ``courier_orders``; a user who has never ordered shows zeroes and a
    null ``last_order_at`` rather than being hidden.
    """

    id: UUID
    phone_e164: str
    email: str | None
    first_name: str | None
    last_name: str | None
    status: str
    created_at: datetime
    order_count: int
    delivered_count: int
    last_order_at: datetime | None


class AdminReportSummary(BaseModel):
    """Real aggregates only — every figure is a COUNT/SUM over live rows.

    Money is integer pesewas. ``delivery_fees_total_pesewas`` sums the
    fee recorded on every courier order (including searching/cancelled);
    ``delivery_fees_delivered_pesewas`` is the delivered-only subset.
    COD outstanding is on the goods basis the money module enforces:
    ``cod_collected_goods_pesewas - cod_remitted_pesewas``.
    """

    generated_at: datetime
    orders_total: int
    orders_by_status: dict[str, int]
    orders_by_payment_state: dict[str, int]
    delivered_count: int
    delivery_fees_total_pesewas: int
    delivery_fees_delivered_pesewas: int
    cod_collected_goods_pesewas: int
    cod_collected_total_pesewas: int
    cod_remitted_pesewas: int
    cod_outstanding_pesewas: int
    merchants_by_status: dict[str, int]
    riders_by_status: dict[str, int]
    customers_count: int
    claims_by_status: dict[str, int]
