"""Rider job flow request/response schemas (design §6, slice 5)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class JobParty(BaseModel):
    name: str
    phone_e164: str
    address_text: str
    area: str
    city: str
    landmark: str | None
    ghana_post_gps: str | None
    latitude: float
    longitude: float


class JobResponse(BaseModel):
    task_id: UUID
    order_id: UUID
    reference: str
    status: str
    proof_type: str | None
    payment_method: str
    payment_state: str
    delivery_fee_pesewas: int
    cod_amount_pesewas: int
    cod_fee_pesewas: int = 0
    total_collectable_pesewas: int
    currency: str
    package_category: str
    package_description: str
    package_weight_kg: float
    package_size_band: str
    package_fragile: bool
    leave_at_door: bool
    leave_at_door_instruction: str | None
    sender: JobParty
    recipient: JobParty
    cancel_fee_pesewas: int
    cancel_fee_state: str
    assigned_at: datetime | None
    picked_up_at: datetime | None
    delivered_at: datetime | None
    # F3 gap closed: attempt counters/lockouts, stage stamps and COD
    # collection state ride along so the rider UI needs no second call.
    pickup_code_attempts: int = 0
    delivery_pin_attempts: int = 0
    pickup_code_locked_at: datetime | None = None
    delivery_pin_locked_at: datetime | None = None
    code_max_attempts: int = 5
    arriving_pickup_at: datetime | None = None
    arriving_dropoff_at: datetime | None = None
    unable_at: datetime | None = None
    returning_at: datetime | None = None
    returned_at: datetime | None = None
    cod_collection_status: str | None = None
    cod_collected_pesewas: int | None = None
    cod_outstanding_pesewas: int | None = None


class CodeConfirm(BaseModel):
    code: str = Field(min_length=4, max_length=4, pattern=r"^\d{4}$")


class CompleteDelivery(BaseModel):
    pin: str | None = Field(default=None, min_length=4, max_length=4, pattern=r"^\d{4}$")
    # D10 exception path: both required when no PIN is supplied.
    without_pin_reason: str | None = Field(default=None, max_length=1000)
    proof_photo_key: str | None = Field(default=None, max_length=512)
    # Slice 7: COD collection recorded at completion (exact amount), or
    # beforehand via POST /deliveries/{id}/cod-collection.
    cod_collected_pesewas: int | None = Field(default=None, ge=0)
    cod_collection_method: str | None = Field(default=None, max_length=10)
    cod_reference: str | None = Field(default=None, max_length=160)


class UnableToDeliver(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    contact_attempts: int = Field(ge=0, le=50)


class CancelOrder(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class CancelResponse(BaseModel):
    order_id: UUID
    reference: str
    status: str
    cancel_fee_pesewas: int
    cancel_fee_state: str
