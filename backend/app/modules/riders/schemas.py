"""Rider onboarding request and response schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RiderApplicationCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    date_of_birth: date
    emergency_contact_name: str = Field(min_length=2, max_length=160)
    emergency_contact_phone: str = Field(min_length=7, max_length=30)

    @field_validator("first_name", "last_name", "emergency_contact_name")
    @classmethod
    def clean_names(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def applicant_must_be_adult(cls, value: date) -> date:
        today = date.today()
        age = today.year - value.year - ((today.month, today.day) < (value.month, value.day))
        if age < 18:
            raise ValueError("Rider applicants must be at least 18 years old")
        if value > today:
            raise ValueError("Date of birth cannot be in the future")
        return value

    @field_validator("emergency_contact_phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        return value.strip()


class RiderVehicleCreate(BaseModel):
    vehicle_type: str
    make: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=80)
    colour: str = Field(min_length=1, max_length=40)
    registration_number: str = Field(min_length=2, max_length=30)

    @field_validator("vehicle_type")
    @classmethod
    def valid_vehicle_type(cls, value: str) -> str:
        value = value.strip().upper()
        if value not in {"MOTORCYCLE", "CAR", "VAN", "BICYCLE"}:
            raise ValueError("Unsupported vehicle type")
        return value

    @field_validator("make", "model", "colour", "registration_number")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value


class RiderDocumentCreate(BaseModel):
    document_type: str
    storage_key: str = Field(min_length=1, max_length=512)
    original_filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=100)
    expires_on: date | None = None

    @field_validator("document_type")
    @classmethod
    def valid_document_type(cls, value: str) -> str:
        value = value.strip().upper()
        allowed = {
            "GOVERNMENT_ID",
            "DRIVERS_LICENCE",
            "VEHICLE_REGISTRATION",
            "VEHICLE_INSURANCE",
            "PROFILE_PHOTO",
        }
        if value not in allowed:
            raise ValueError("Unsupported document type")
        return value

    @field_validator("storage_key")
    @classmethod
    def private_storage_key_only(cls, value: str) -> str:
        value = value.strip()
        if (
            not value
            or "://" in value
            or value.startswith(("/", "\\"))
            or "\\" in value
            or ".." in value.split("/")
        ):
            raise ValueError("A valid private object-storage key is required")
        return value

    @field_validator("mime_type")
    @classmethod
    def allowed_mime_type(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"application/pdf", "image/jpeg", "image/png", "image/webp"}:
            raise ValueError("Only PDF, JPEG, PNG and WebP documents are accepted")
        return value

    @field_validator("original_filename")
    @classmethod
    def clean_filename(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value


class RiderProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    first_name: str
    last_name: str
    date_of_birth: date
    emergency_contact_name: str
    emergency_contact_phone_e164: str
    status: str
    rejection_reason: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # Sender ratings aggregate; average None until first rating.
    rating_average: float | None = None
    rating_count: int = 0


class RiderVehicleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rider_id: UUID
    vehicle_type: str
    make: str
    model: str
    colour: str
    registration_number: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class RiderDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rider_id: UUID
    document_type: str
    original_filename: str
    mime_type: str
    expires_on: date | None
    status: str
    review_note: str | None
    reviewed_at: datetime | None
    created_at: datetime
