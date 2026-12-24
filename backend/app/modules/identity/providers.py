"""Configured provider dependencies for identity delivery services."""

from fastapi import HTTPException, status

from app.core.config import get_settings
from app.modules.identity.arkesel import ArkeselSmsSender
from app.modules.identity.notifications import SmsSender


def get_sms_sender() -> SmsSender:
    """Build the Arkesel adapter or fail closed when configuration is absent."""
    settings = get_settings()
    if not settings.arkesel_api_key or not settings.arkesel_sender_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SMS verification is temporarily unavailable",
        )
    return ArkeselSmsSender(
        api_key=settings.arkesel_api_key,
        sender_id=settings.arkesel_sender_id,
        sandbox=settings.arkesel_sandbox,
    )
