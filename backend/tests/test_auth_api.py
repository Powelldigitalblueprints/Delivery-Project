"""Focused tests for authentication endpoint routing and fail-closed SMS setup."""

from fastapi.testclient import TestClient

from app.main import app
from app.modules.identity.providers import get_sms_sender


def test_registration_fails_closed_without_sms_provider() -> None:
    response = TestClient(app).post(
        "/api/v1/auth/register",
        json={"phone": "0241234567", "password": "Correct-Horse-Battery-9"},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "SMS verification is temporarily unavailable"


def test_authentication_routes_are_registered() -> None:
    paths = {route.path for route in app.routes}
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/verify-phone" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/refresh" in paths
    assert "/api/v1/auth/logout" in paths
    assert "/api/v1/auth/password-reset/request" in paths
    assert "/api/v1/auth/password-reset/confirm" in paths
    assert "/api/v1/auth/me" in paths
