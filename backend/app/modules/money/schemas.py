"""Request/response schemas for money endpoints (slice 7)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class PaymentIntentCreate(BaseModel):
    purpose: str = Field(default="PREPAID_DELIVERY_FEE", max_length=30)
    payer_phone: str | None = Field(default=None, max_length=30)


class PaymentIntentResponse(BaseModel):
    id: UUID
    order_id: UUID
    purpose: str
    amount_pesewas: int
    currency: str
    provider: str
    provider_reference: str | None
    status: str
    instructions: str | None = None
    checkout_url: str | None = None
    checkout_id: str | None = None
    estimated_fee_pesewas: int = 0
    actual_fee_pesewas: int | None = None
    expires_at: datetime | None
    captured_at: datetime | None
    created_at: datetime


class CodCollectionCreate(BaseModel):
    method: str = Field(max_length=10)  # CASH | MOMO
    collected_total_pesewas: int = Field(ge=0)
    reference: str | None = Field(default=None, max_length=160)


class CodCollectionResponse(BaseModel):
    id: UUID
    order_id: UUID
    task_id: UUID
    rider_id: UUID
    method: str
    status: str
    expected_goods_pesewas: int
    expected_fee_pesewas: int
    expected_cod_fee_pesewas: int
    expected_total_pesewas: int
    collected_total_pesewas: int
    collected_goods_pesewas: int
    remitted_pesewas: int
    outstanding_pesewas: int
    reference: str | None
    collected_at: datetime
    remit_due_at: datetime | None


class RemittanceCreate(BaseModel):
    amount_pesewas: int = Field(gt=0)
    method: str = Field(default="MOMO", max_length=10)
    reference: str | None = Field(default=None, max_length=160)


class RemittanceResponse(BaseModel):
    id: UUID
    rider_id: UUID
    amount_pesewas: int
    method: str
    reference: str | None
    outstanding_after_pesewas: int
    created_at: datetime


class RiderEarningsResponse(BaseModel):
    rider_id: UUID
    earnings_owed_pesewas: int
    fee_cash_held_pesewas: int
    cod_cash_outstanding_pesewas: int
    cod_cash_cap_pesewas: int
    cod_max_per_order_pesewas: int
    cod_on_probation: bool
    cod_overdue_pesewas: int
    completed_deliveries: int


class RiderEarningsHistoryEntry(BaseModel):
    task_id: UUID
    reference: str
    completed_at: datetime
    earnings_pesewas: int
    cod_collected_pesewas: int


class FeeChargeResponse(BaseModel):
    id: UUID
    kind: str
    amount_pesewas: int
    rider_share_pesewas: int
    source: str
    state: str
    created_at: datetime


class RefundResponse(BaseModel):
    id: UUID
    order_id: UUID
    amount_pesewas: int
    reason: str
    status: str
    provider_reference: str | None
    created_at: datetime


class RefundCreate(BaseModel):
    order_id: UUID
    amount_pesewas: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=1000)


class OrderMoneyResponse(BaseModel):
    order_id: UUID
    reference: str
    payment_method: str
    payment_state: str
    delivery_fee_pesewas: int
    cod_amount_pesewas: int
    cod_fee_pesewas: int
    total_collectable_pesewas: int
    escrow_held_pesewas: int
    cancel_fee_pesewas: int
    cancel_fee_state: str
    collection: CodCollectionResponse | None = None
    fee_charges: list[FeeChargeResponse] = []
    refunds: list[RefundResponse] = []
    payment_intents: list[PaymentIntentResponse] = []


class PayoutBatchCreate(BaseModel):
    rider_ids: list[UUID] | None = None


class PayoutItemResponse(BaseModel):
    rider_id: UUID
    gross_pesewas: int
    cash_offset_pesewas: int
    net_pesewas: int
    status: str


class PayoutBatchResponse(BaseModel):
    id: UUID
    status: str
    provider: str
    provider_reference: str | None
    total_gross_pesewas: int
    total_cash_offset_pesewas: int
    total_net_pesewas: int
    items: list[PayoutItemResponse] = []
    paid_at: datetime | None
    created_at: datetime


class ReconciliationResponse(BaseModel):
    ledger_total_debit_pesewas: int
    ledger_total_credit_pesewas: int
    ledger_balanced: bool
    account_balances: dict[str, int]
    provider_clearing_pesewas: int
    escrow_held_pesewas: int
    sender_cod_payable_pesewas: int
    rider_earnings_owed_pesewas: int
    rider_cash_outstanding_pesewas: int
    customer_receivables_pesewas: int
    claims_reserve_pesewas: int
    open_cod_collections: list[CodCollectionResponse] = []
    overdue_cod_collections: list[CodCollectionResponse] = []
    payment_intents_by_status: dict[str, int] = {}


class WebhookResponse(BaseModel):
    status: str
    replayed: bool
    detail: str


class PaymentConfigResponse(BaseModel):
    provider: str
    bachs_enabled: bool
    momo_available: bool
    cod_cash_available: bool
    bachs_fee_bps: int


class CodMomoCheckoutResponse(BaseModel):
    collection: CodCollectionResponse
    intent: PaymentIntentResponse | None = None
    checkout_url: str | None = None
    amount_pesewas: int
    goods_pesewas: int
    estimated_bachs_fee_pesewas: int
    sender_payable_after_fee_pesewas: int
    settled: bool


class WebhookEventResponse(BaseModel):
    id: UUID
    provider: str
    provider_event_id: str
    event_type: str
    payment_intent_id: UUID | None
    status: str
    created_at: datetime


class MarkPaidCreate(BaseModel):
    evidence_reference: str = Field(min_length=3, max_length=500)


class ReconcileResponse(BaseModel):
    checked: int
    captured: int
    closed: int
    pending_seen: int
    stopped: str | None = None
