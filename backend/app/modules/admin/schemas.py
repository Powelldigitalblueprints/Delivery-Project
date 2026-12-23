"""Administrator review request and response schemas."""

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
