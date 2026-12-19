"""Fail-closed provider dependencies for identity delivery services."""

from fastapi import HTTPException, status

from app.modules.identity.otp import SmsSender


def get_sms_sender() -> SmsSender:
    """Return the configured SMS adapter.

    No provider has been selected or configured yet. The API must not pretend
    that an OTP was sent, so this dependency fails closed until an adapter is
    supplied through application configuration or dependency injection.
    """
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="SMS verification is temporarily unavailable",
    )
