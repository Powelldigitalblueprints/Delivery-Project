"""Request and response schemas for customer profiles and saved addresses."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CustomerProfileUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    profile_photo_url: str | None = Field(default=None, max_length=2048)

    @field_validator("first_name", "last_name")
    @classmethod
    def trim_names(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be blank")
        return value


class CustomerProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    first_name: str | None
    last_name: str | None
    profile_photo_url: str | None
    created_at: datetime
    updated_at: datetime


class AddressCreate(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    recipient_name: str = Field(min_length=1, max_length=160)
    recipient_phone: str = Field(min_length=7, max_length=30)
    address_line_1: str = Field(min_length=1, max_length=240)
    address_line_2: str | None = Field(default=None, max_length=240)
    area: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=120)
    region: str = Field(min_length=1, max_length=120)
    country_code: str = Field(default="GH", min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=24)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    place_id: str | None = Field(default=None, max_length=255)
    delivery_instructions: str | None = Field(default=None, max_length=2000)
    is_default: bool = False

    @field_validator(
        "label", "recipient_name", "address_line_1", "address_line_2",
        "area", "city", "region", "postal_code", "place_id", "delivery_instructions"
    )
    @classmethod
    def trim_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Address text fields cannot be blank")
        return value

    @field_validator("country_code")
    @classmethod
    def normalize_country_code(cls, value: str) -> str:
        value = value.strip().upper()
        if len(value) != 2:
            raise ValueError("Country code must contain two letters")
        return value

    @model_validator(mode="after")
    def coordinates_must_be_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together")
        return self


class AddressUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=40)
    recipient_name: str | None = Field(default=None, min_length=1, max_length=160)
    recipient_phone: str | None = Field(default=None, min_length=7, max_length=30)
    address_line_1: str | None = Field(default=None, min_length=1, max_length=240)
    address_line_2: str | None = Field(default=None, max_length=240)
    area: str | None = Field(default=None, min_length=1, max_length=120)
    city: str | None = Field(default=None, min_length=1, max_length=120)
    region: str | None = Field(default=None, min_length=1, max_length=120)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=24)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    place_id: str | None = Field(default=None, max_length=255)
    delivery_instructions: str | None = Field(default=None, max_length=2000)
    is_default: bool | None = None

    @model_validator(mode="after")
    def is_default_cannot_be_null(self):
        if "is_default" in self.model_fields_set and self.is_default is None:
            raise ValueError("is_default cannot be null")
        return self

    @field_validator("country_code")
    @classmethod
    def normalize_country_code(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Country code cannot be null")
        value = value.strip().upper()
        if len(value) != 2:
            raise ValueError("Country code must contain two letters")
        return value

    @field_validator("recipient_phone")
    @classmethod
    def phone_cannot_be_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Recipient phone cannot be null")
        return value.strip()

    @field_validator(
        "label", "recipient_name", "address_line_1", "address_line_2",
        "area", "city", "region", "postal_code", "place_id", "delivery_instructions"
    )
    @classmethod
    def trim_update_text(cls, value: str | None, info) -> str | None:
        required_fields = {"label", "recipient_name", "address_line_1", "area", "city", "region"}
        if value is None:
            if info.field_name in required_fields:
                raise ValueError("This field cannot be null")
            return None
        value = value.strip()
        if not value and info.field_name in {"label", "recipient_name", "address_line_1", "area", "city", "region"}:
            raise ValueError("This field cannot be blank")
        return value or None

    @model_validator(mode="after")
    def coordinates_must_be_paired(self):
        fields = self.model_fields_set
        if ("latitude" in fields) != ("longitude" in fields):
            raise ValueError("Latitude and longitude must be updated together")
        return self


class AddressResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    label: str
    recipient_name: str
    recipient_phone_e164: str
    address_line_1: str
    address_line_2: str | None
    area: str
    city: str
    region: str
    country_code: str
    postal_code: str | None
    latitude: float | None
    longitude: float | None
    place_id: str | None
    delivery_instructions: str | None
    is_default: bool
    created_at: datetime
    updated_at: datetime
