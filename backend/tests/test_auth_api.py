"""Focused tests for authentication endpoint routing and fail-closed SMS setup."""

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import app


class RegistrationSessionStub:
    """Minimal database stub for the fail-closed registration test."""

    def scalar(self, statement):
        return None

    def add(self, instance):
        self.added_instance = instance

    def flush(self):
        pass

    def rollback(self):
        pass


def test_registration_fails_closed_without_sms_provider() -> None:
    def override_get_db():
        yield RegistrationSessionStub()

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).post(
            "/api/v1/auth/register",
            json={"phone": "0241234567", "password": "Correct-Horse-Battery-9"},
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json()["detail"] == "SMS verification is temporarily unavailable"


def test_authentication_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/verify-phone" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/refresh" in paths
    assert "/api/v1/auth/logout" in paths
    assert "/api/v1/auth/password-reset/request" in paths
    assert "/api/v1/auth/password-reset/confirm" in paths
    assert "/api/v1/auth/me" in paths
