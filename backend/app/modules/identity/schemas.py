"""Request and response schemas for customer identity endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RegisterRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    phone: str = Field(min_length=7, max_length=30)
    password: str = Field(min_length=12, max_length=128)
    email: str | None = Field(default=None, max_length=320)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not normalized or "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
            raise ValueError("Enter a valid email address")
        return normalized


class VerifyPhoneRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)
    code: str = Field(pattern=r"^[0-9]{6}$")


class ResendVerificationRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)


class LoginRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=256)


class PasswordResetRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)


class PasswordResetConfirmRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=30)
    code: str = Field(pattern=r"^[0-9]{6}$")
    new_password: str = Field(min_length=12, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str
    access_expires_at: datetime
    refresh_expires_at: datetime


class MessageResponse(BaseModel):
    message: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    phone_e164: str
    email: str | None
    status: str
    # F4 gap closed: UI role-gating reads these; enforcement stays
    # per-endpoint permission checks (no implicit admin shortcut).
    display_name: str | None = None
    roles: list[str] = []
    permissions: list[str] = []
