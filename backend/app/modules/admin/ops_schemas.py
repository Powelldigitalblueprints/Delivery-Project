"""Request/response schemas for admin ops (design §6, slice 8)."""

from datetime import datetime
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
