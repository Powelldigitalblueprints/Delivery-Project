"""Request/response schemas for admin ops (design §6, slice 8)."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class UnlockCodeRequest(BaseModel):
    code_type: Literal["PICKUP_CODE", "DELIVERY_PIN"]
    reason: str = Field(min_length=3, max_length=2000)


class UnlockCodeResponse(BaseModel):
    order_id: UUID
    reference: str
    code_type: str
    previous_attempts: int
    locked_at: datetime
    unlocked: bool = True


class LockedCodeItem(BaseModel):
    order_id: UUID
    reference: str
    status: str
    pickup_code_locked_at: datetime | None
    delivery_pin_locked_at: datetime | None
    pickup_code_attempts: int
    delivery_pin_attempts: int


class ForceTransitionRequest(BaseModel):
    to_status: str = Field(min_length=3, max_length=30)
    reason: str = Field(min_length=3, max_length=2000)
    # Required only for SEARCHING -> ASSIGNED (force-assign).
    rider_id: UUID | None = None


class ForceReassignRequest(BaseModel):
    rider_id: UUID
    reason: str = Field(min_length=3, max_length=2000)
    # Required once the parcel is picked up (custody handover).
    custody_note: str | None = Field(default=None, max_length=2000)


class AdminDeliveryResponse(BaseModel):
    task_id: UUID
    order_id: UUID | None
    reference: str | None
    status: str
    assigned_rider_id: UUID | None
    proof_type: str | None
    version: int
    delivered_at: datetime | None
    returned_at: datetime | None


class WithoutPinItemResponse(BaseModel):
    task_id: UUID
    order_id: UUID | None
    reference: str | None
    status: str
    assigned_rider_id: UUID | None
    proof_photo_key: str | None
    reason: str | None
    delivered_at: datetime | None
    disposition: str | None
    disposition_note: str | None
    dispositioned_at: datetime | None


class WithoutPinDispositionRequest(BaseModel):
    disposition: Literal["ACCEPTED", "ESCALATED", "INVALID_PROOF"]
    note: str = Field(min_length=3, max_length=2000)


class ContactRevealResponse(BaseModel):
    id: UUID
    task_id: UUID
    order_id: UUID | None
    viewer_user_id: UUID
    viewer_role: str
    revealed_fields: str
    created_at: datetime


class SuspensionEffectsResponse(BaseModel):
    cancelled_offer_task_id: UUID | None
    cascaded_offer_rider_id: UUID | None
    released_task_id: UUID | None
    handover_required_task_id: UUID | None
    set_offline: bool


# --- F4-gap reads: board / tasks / dispatch / pricing / audit ---------


class BoardPoint(BaseModel):
    latitude: float
    longitude: float


class BoardTimelineEvent(BaseModel):
    status: str
    at: datetime
    actor_type: str | None = None
    note: str | None = None


class BoardTaskResponse(BaseModel):
    task_id: UUID
    order_id: UUID | None
    reference: str | None
    status: str
    assigned_rider_id: UUID | None
    rider_name: str | None
    pickup_area: str | None
    pickup_city: str | None
    dropoff_area: str | None
    dropoff_city: str | None
    pickup: BoardPoint | None
    dropoff: BoardPoint | None
    payment_method: str | None
    payment_state: str | None
    cod_amount_pesewas: int
    delivery_fee_pesewas: int
    declared_value_pesewas: int
    protection_selected: bool
    proof_type: str | None
    version: int
    searching_started_at: datetime | None
    assigned_at: datetime | None
    picked_up_at: datetime | None
    delivered_at: datetime | None
    returned_at: datetime | None
    created_at: datetime
    updated_at: datetime
    timeline: list[BoardTimelineEvent]


class BoardRiderDocument(BaseModel):
    id: UUID
    type: str
    status: str
    expires_on: date | None = None


class BoardRiderResponse(BaseModel):
    rider_id: UUID
    name: str
    status: str
    is_online: bool
    latitude: float | None
    longitude: float | None
    last_location_at: datetime | None
    active_task_reference: str | None
    cod_outstanding_pesewas: int
    cod_cap_pesewas: int
    documents: list[BoardRiderDocument]


class DispatchOfferViewResponse(BaseModel):
    offer_id: UUID
    task_id: UUID
    reference: str | None
    rider_id: UUID
    rider_name: str | None
    status: str
    ring_m: int
    distance_to_pickup_m: int | None
    offered_at: datetime
    expires_at: datetime
    responded_at: datetime | None


class AdminAlertResponse(BaseModel):
    id: str
    severity: str
    kind: str
    title: str
    detail: str
    reference: str | None


class BoardKpis(BaseModel):
    online_riders: int
    active_tasks: int
    searching_tasks: int
    live_offers: int
    expired_offers: int
    declined_offers: int
    cod_cash_outstanding_pesewas: int
    alerts: int


class AdminBoardResponse(BaseModel):
    generated_at: datetime
    kpis: BoardKpis
    alerts: list[AdminAlertResponse]
    riders: list[BoardRiderResponse]
    tasks: list[BoardTaskResponse]
    offers: list[DispatchOfferViewResponse]


class AdminTaskListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    tasks: list[BoardTaskResponse]


class AdminCodCollectionView(BaseModel):
    status: str
    method: str
    expected_total_pesewas: int
    collected_total_pesewas: int
    outstanding_pesewas: int
    remit_due_at: datetime | None


class AdminTaskDetailResponse(BoardTaskResponse):
    offers: list[DispatchOfferViewResponse]
    cod_collection: AdminCodCollectionView | None


class RiderEligibilityResponse(BaseModel):
    rider_id: UUID
    rider_name: str
    eligible: bool
    is_reoffer: bool
    reasons: list[str]
    is_online: bool
    location_age_seconds: int | None
    location_accuracy_m: int | None = None
    distance_to_pickup_m: int | None


class TaskDiagnosticsResponse(BaseModel):
    task_id: UUID
    reference: str | None
    pickup_area: str | None = None
    searching_started_at: datetime | None
    riders: list[RiderEligibilityResponse]


class DispatchMonitorResponse(BaseModel):
    generated_at: datetime
    online_riders: int
    searching_tasks: int
    live_offers: int
    expired_offers: int
    declined_offers: int
    offers: list[DispatchOfferViewResponse]
    diagnostics: list[TaskDiagnosticsResponse] = []


class PricingConfigResponse(BaseModel):
    """Read-only settled config (D1-D10); env changes need a restart."""

    pricing_version: str
    base_fare_pesewas: int
    per_km_pesewas: int
    minimum_fare_pesewas: int
    cancel_fee_en_route_pesewas: int
    wait_free_minutes: int
    wait_per_minute_pesewas: int
    wait_cap_pesewas: int
    rider_share_percent: int
    rider_minimum_pesewas: int
    road_factor: float
    quote_ttl_seconds: int
    surge_enabled: bool
    surge_multiplier: float
    surge_max_multiplier: float
    dispatch_offer_expiry_seconds: int
    dispatch_ring_radii_m: list[int]
    dispatch_search_timeout_seconds: int
    dispatch_location_freshness_seconds: int
    liability_max_declared_pesewas: int
    liability_included_cover_pesewas: int
    liability_protection_rate_bps: int
    liability_protection_min_pesewas: int
    liability_protected_max_declared_pesewas: int
    claim_window_business_days: int
    claims_reserve_per_order_pesewas: int
    cod_cash_max_per_order_pesewas: int
    cod_rider_cash_cap_pesewas: int
    cod_remit_deadline_time: str
    cod_remit_after_cap_hours: int
    cod_fee_pesewas: int
    cod_fee_rider_share_pesewas: int
    cod_momo_max_per_order_pesewas: int
    cod_probation_deliveries: int
    cod_probation_days: int
    cod_probation_max_per_order_pesewas: int
    cod_probation_cash_cap_pesewas: int


class AuditLogEntry(BaseModel):
    id: UUID
    source: str  # ADMIN_AUDIT | ADMIN_REVIEW
    actor_user_id: UUID | None
    action: str
    entity_type: str
    entity_id: UUID | None
    reason: str | None
    metadata: dict | None
    created_at: datetime


class AuditLogResponse(BaseModel):
    total: int
    limit: int
    offset: int
    entries: list[AuditLogEntry]


class DocumentAccessResponse(BaseModel):
    document_id: UUID
    url: str
    expires_at: datetime
