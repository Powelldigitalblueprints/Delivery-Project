"""Request/response schemas for courier quote + confirm (design §6)."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

_GHANA_POST_GPS = re.compile(r"^[A-Z]{2}-\d{3,4}-\d{4}$")

PaymentMethod = Literal["MOMO_PREPAID", "COD_CASH", "COD_MOMO"]
DeliveryFeePayer = Literal["SENDER", "RECIPIENT"]


class AddressSnapshot(BaseModel):
    address_text: str = Field(min_length=1, max_length=480)
    area: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=120)
    landmark: str | None = Field(default=None, max_length=240)
    ghana_post_gps: str | None = Field(default=None, max_length=16)
    # Coordinates are required: dispatch cannot run without them (§1).
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    @field_validator("address_text", "area", "city", "landmark")
    @classmethod
    def trim_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Address text fields cannot be blank")
        return value

    @field_validator("ghana_post_gps")
    @classmethod
    def validate_ghana_post_gps(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().upper()
        if not _GHANA_POST_GPS.match(value):
            raise ValueError("GhanaPost GPS code must look like GA-123-4567")
        return value


class PackageDetails(BaseModel):
    category: Literal[
        "PARCEL", "FOOD", "ELECTRONICS", "CLOTHING", "FRAGILE_GOODS", "OTHER"
    ]
    description: str = Field(min_length=1, max_length=480)
    # Motorcycle limit (design §1); declared-value cap is decision D4.
    weight_kg: float = Field(gt=0, le=15)
    size_band: Literal["SMALL", "MEDIUM", "LARGE"]
    declared_value_pesewas: int = Field(default=0, ge=0)
    fragile: bool = False
    photo_key: str | None = Field(default=None, max_length=512)
    # Sender attests the parcel holds no prohibited items (letters,
    # alcohol, medication, dangerous or illegal goods).
    prohibited_items_attested: bool
    attestation_version: str = Field(min_length=1, max_length=40)

    @field_validator("description", "attestation_version")
    @classmethod
    def trim_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Package text fields cannot be blank")
        return value

    @model_validator(mode="after")
    def attestation_required(self):
        if not self.prohibited_items_attested:
            raise ValueError(
                "Sender must attest the package contains no prohibited items"
            )
        return self


class CourierQuoteCreate(BaseModel):
    sender_name: str = Field(min_length=1, max_length=160)
    sender_phone: str = Field(min_length=7, max_length=30)
    recipient_name: str = Field(min_length=1, max_length=160)
    recipient_phone: str = Field(min_length=7, max_length=30)
    pickup: AddressSnapshot
    dropoff: AddressSnapshot
    package: PackageDetails
    payment_method: PaymentMethod
    delivery_fee_payer: DeliveryFeePayer | None = None
    cod_amount_pesewas: int = Field(default=0, ge=0)
    # Slice 8 (decision D4 (settled 2026-12-23)): optional declared-value protection,
    # priced at quote time (3% of declared value, min GH₵5 by default).
    declared_value_protection: bool = False
    leave_at_door: bool = False
    leave_at_door_instruction: str | None = Field(default=None, max_length=2000)

    @field_validator("sender_name", "recipient_name")
    @classmethod
    def trim_names(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_payment_and_leave_at_door(self):
        if self.payment_method == "MOMO_PREPAID":
            if self.cod_amount_pesewas:
                raise ValueError("Prepaid orders cannot carry a COD amount")
            if self.delivery_fee_payer == "RECIPIENT":
                raise ValueError("Prepaid delivery fee is paid by the sender")
            self.delivery_fee_payer = "SENDER"
        else:
            # COD: recipient pays by default; sender may still prepay the
            # delivery fee while the rider collects the goods amount.
            self.delivery_fee_payer = self.delivery_fee_payer or "RECIPIENT"
        if self.leave_at_door:
            instruction = (self.leave_at_door_instruction or "").strip()
            if not instruction:
                raise ValueError(
                    "Leave-at-door requires the sender's written instruction"
                )
            self.leave_at_door_instruction = instruction
        elif self.leave_at_door_instruction:
            raise ValueError("Leave-at-door instruction requires leave_at_door=true")
        return self


class CourierQuoteResponse(BaseModel):
    id: UUID
    status: str
    distance_m: int
    straight_line_m: int
    # OSRM_ROAD (routed) | HAVERSINE_ROAD_FACTOR (straight-line
    # estimate). Clients must label the fallback as an estimate.
    distance_source: str
    # Routed pickup->dropoff duration only (ceil minutes); null on
    # the straight-line fallback — no ETA is invented from it.
    eta_minutes: int | None = None
    eta_source: str | None = None  # OSRM_ROAD when eta_minutes is set
    delivery_fee_pesewas: int
    rider_earnings_estimate_pesewas: int
    cod_amount_pesewas: int
    cod_fee_pesewas: int = 0
    protection_selected: bool = False
    protection_fee_pesewas: int = 0
    total_collectable_pesewas: int
    currency: str
    payment_method: str
    delivery_fee_payer: str
    pricing_snapshot: dict
    quoted_at: datetime
    expires_at: datetime


class CourierOrderConfirm(BaseModel):
    quote_id: UUID


class CourierOrderResponse(BaseModel):
    id: UUID
    reference: str
    quote_id: UUID
    delivery_task_id: UUID
    status: str
    payment_method: str
    payment_state: str
    delivery_fee_pesewas: int
    cod_amount_pesewas: int
    cod_fee_pesewas: int = 0
    protection_selected: bool = False
    protection_fee_pesewas: int = 0
    total_collectable_pesewas: int
    currency: str
    leave_at_door: bool
    pin_sms_enqueued: bool
    # Plain codes are returned exactly once, in the confirm response.
    # Reads and idempotent replays always return null here.
    pickup_code: str | None = None
    delivery_pin: str | None = None
    # Slice 6 recipient tracking link; plain token once, at confirm.
    tracking_token: str | None = None
    tracking_url: str | None = None
    confirmed_at: datetime
    created_at: datetime
    codes_reissue_count: int = 0


class CodeReissueResponse(BaseModel):
    """New plain codes, returned exactly once to the owning sender."""

    order_id: UUID
    reference: str
    pickup_code: str
    delivery_pin: str
    codes_reissue_count: int
    reissues_remaining: int
    pin_sms_enqueued: bool
