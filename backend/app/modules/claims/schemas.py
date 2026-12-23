"""Request/response schemas for claims (design §6, slice 8)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class ClaimCreate(BaseModel):
    claim_type: Literal["DAMAGE", "LOSS"]
    description: str = Field(min_length=3, max_length=2000)
    claimed_amount_pesewas: int = Field(gt=0)
    # Photo evidence references are required (design §5); the service
    # enforces non-empty after trimming as well.
    evidence_photo_keys: list[str] = Field(min_length=1, max_length=20)
    proof_of_value_key: str | None = Field(default=None, max_length=512)

    @field_validator("description")
    @classmethod
    def trim_description(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Description cannot be blank")
        return value


class ClaimApprove(BaseModel):
    # Defaults pay the full entitlement (capped goods + fee refund).
    approved_goods_pesewas: int | None = Field(default=None, ge=0)
    approved_fee_refund_pesewas: int | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=2000)


class ClaimReject(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class ClaimPay(BaseModel):
    payout_reference: str = Field(min_length=1, max_length=160)
    payout_method: Literal["MOMO", "BANK", "CASH"] = "MOMO"


class ClaimResponse(BaseModel):
    id: UUID
    order_id: UUID
    task_id: UUID
    claimant_user_id: UUID
    claim_type: str
    status: str
    description: str
    claimed_amount_pesewas: int
    declared_value_pesewas: int
    protection_selected: bool
    protection_fee_pesewas: int
    cover_cap_pesewas: int
    delivery_fee_pesewas: int
    evidence_photo_keys: list[str]
    proof_of_value_key: str | None
    window_anchor_at: datetime
    claim_deadline_at: datetime
    submitted_at: datetime
    approved_goods_pesewas: int | None
    approved_fee_refund_pesewas: int | None
    approved_total_pesewas: int | None
    reserve_draw_pesewas: int
    platform_shortfall_pesewas: int
    approved_at: datetime | None
    rejection_reason: str | None
    rejected_at: datetime | None
    payout_method: str | None
    payout_reference: str | None
    paid_at: datetime | None
    created_at: datetime
    updated_at: datetime
