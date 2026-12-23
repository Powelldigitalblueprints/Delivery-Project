"""Dispatch API schemas (design §6, slice 4)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class AvailabilityUpdate(BaseModel):
    is_online: bool


class AvailabilityResponse(BaseModel):
    rider_id: UUID
    is_online: bool
    online_since: datetime | None
    last_latitude: float | None
    last_longitude: float | None
    last_location_at: datetime | None


class LocationUpdate(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: int | None = Field(default=None, ge=0)


class OfferDecline(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class OfferResponse(BaseModel):
    """Offer card: areas and money only, no full addresses/phones (§3)."""

    id: UUID
    task_id: UUID
    status: str
    ring_m: int
    distance_to_pickup_m: int | None
    pickup_area: str | None
    dropoff_area: str | None
    trip_distance_m: int | None
    delivery_fee_pesewas: int | None
    rider_earnings_estimate_pesewas: int | None
    cod_amount_pesewas: int | None
    currency: str
    offered_at: datetime
    expires_at: datetime
