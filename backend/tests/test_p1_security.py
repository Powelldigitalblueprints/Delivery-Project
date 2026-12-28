"""P1 backend hardening: tracking link, docs gating, headers, rate limits."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.core.middleware import classify_sensitive_path
from app.main import create_app
from app.modules.tracking.service import TrackingConfig, tracking_url


def _client(**overrides) -> TestClient:
    overrides.setdefault("jwt_secret_key", "test-jwt-secret-for-p1-tests-only")
    return TestClient(create_app(Settings(**overrides)), raise_server_exceptions=False)


# --- (1) recipient SMS link aligns with the frontend /t/:token route ---


def test_tracking_url_uses_frontend_t_route() -> None:
    config = TrackingConfig(share_base_url="https://yenkopa.com")
    assert tracking_url(config, "tok123") == "https://yenkopa.com/t/tok123"


def test_tracking_url_strips_trailing_slash_and_handles_unset() -> None:
    config = TrackingConfig(share_base_url="https://yenkopa.com/")
    assert tracking_url(config, "tok123") == "https://yenkopa.com/t/tok123"
    assert tracking_url(TrackingConfig(), "tok123") is None


# --- (2) public API docs gated by environment / ENABLE_API_DOCS ---


@pytest.mark.parametrize("env", ["production", "staging"])
def test_docs_disabled_in_deployed_envs_by_default(env: str) -> None:
    client = _client(app_env=env)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path
    # The API itself is unaffected.
    assert client.get("/health/live").status_code == 200


@pytest.mark.parametrize("env", ["development", "test"])
def test_docs_enabled_in_dev_and_test_by_default(env: str) -> None:
    client = _client(app_env=env)
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_enable_api_docs_overrides_environment_both_ways() -> None:
    forced_on = _client(app_env="production", enable_api_docs=True)
    assert forced_on.get("/openapi.json").status_code == 200
    forced_off = _client(app_env="development", enable_api_docs=False)
    assert forced_off.get("/openapi.json").status_code == 404
    assert forced_off.get("/docs").status_code == 404


def test_api_docs_enabled_property() -> None:
    assert Settings(app_env="production").api_docs_enabled is False
    assert Settings(app_env="staging").api_docs_enabled is False
    assert Settings(app_env="development").api_docs_enabled is True
    assert Settings(app_env="production", enable_api_docs=True).api_docs_enabled
    assert not Settings(app_env="test", enable_api_docs=False).api_docs_enabled


# --- (3) security headers ---


def test_security_headers_on_api_and_health_responses() -> None:
    client = _client(app_env="production")
    for path in ("/health/live", "/api/v1/health", "/"):
        headers = client.get(path).headers
        assert headers["x-content-type-options"] == "nosniff", path
        assert headers["x-frame-options"] == "DENY", path
        assert headers["referrer-policy"] == "no-referrer", path
        assert "camera=()" in headers["permissions-policy"], path
        csp = headers["content-security-policy"]
        assert "default-src 'none'" in csp, path
        assert "frame-ancestors 'none'" in csp, path
        assert headers["strict-transport-security"].startswith("max-age="), path
    # Sensitive API payloads are never shared-cacheable.
    assert client.get("/api/v1/health").headers["cache-control"] == "no-store"


def test_no_hsts_in_development() -> None:
    headers = _client(app_env="development").get("/health/live").headers
    assert "strict-transport-security" not in headers
    assert headers["x-content-type-options"] == "nosniff"


def test_docs_paths_get_scoped_csp_when_docs_enabled() -> None:
    client = _client(app_env="development")
    csp = client.get("/docs").headers["content-security-policy"]
    assert "cdn.jsdelivr.net" in csp  # Swagger UI assets still load
    api_csp = client.get("/api/v1/health").headers["content-security-policy"]
    assert "cdn.jsdelivr.net" not in api_csp


def test_security_headers_present_on_404() -> None:
    response = _client(app_env="production").get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.headers["x-content-type-options"] == "nosniff"


# --- (4) rate limiting on sensitive paths ---


def test_classify_sensitive_path() -> None:
    assert classify_sensitive_path("POST", "/api/v1/auth/login") == "auth"
    assert classify_sensitive_path("POST", "/api/v1/auth/verify-phone") == "auth"
    assert classify_sensitive_path("POST", "/api/v1/auth/resend-verification") == "auth"
    assert classify_sensitive_path("POST", "/api/v1/auth/password-reset/request") == "auth"
    assert classify_sensitive_path("GET", "/api/v1/track/abc123") == "tracking"
    assert classify_sensitive_path("POST", "/api/v1/uploads") == "uploads"
    assert classify_sensitive_path("POST", "/api/v1/uploads/presign") == "uploads"
    # Not sensitive / wrong method / outside the API prefix.
    assert classify_sensitive_path("GET", "/api/v1/auth/me") is None
    assert classify_sensitive_path("GET", "/api/v1/health") is None
    assert classify_sensitive_path("OPTIONS", "/api/v1/auth/login") is None
    assert classify_sensitive_path("POST", "/auth/login") is None
    assert classify_sensitive_path("GET", "/api/v1/courier/orders/x/tracking") is None


def test_auth_rate_limit_returns_429_with_retry_after_and_headers() -> None:
    client = _client(rate_limit_auth_max_requests=3)
    # Invalid bodies fail validation (422) without touching the DB;
    # the limiter counts attempts regardless of outcome.
    for _ in range(3):
        assert client.post("/api/v1/auth/verify-phone", json={}).status_code == 422
    response = client.post("/api/v1/auth/verify-phone", json={})
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1
    assert response.json()["detail"].startswith("Too many requests")
    # 429s still carry the security headers (headers are outermost).
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_rate_limit_buckets_are_independent() -> None:
    client = _client(rate_limit_auth_max_requests=1, rate_limit_uploads_max_requests=5)
    assert client.post("/api/v1/auth/verify-phone", json={}).status_code == 422
    assert client.post("/api/v1/auth/verify-phone", json={}).status_code == 429
    # Uploads bucket is untouched by the exhausted auth bucket
    # (unauthenticated presign is a fast 401, not a 429).
    assert client.post("/api/v1/uploads/presign", json={}).status_code != 429
    # Non-sensitive paths are never limited.
    for _ in range(5):
        assert client.get("/health/live").status_code == 200


def test_rate_limit_can_be_disabled() -> None:
    client = _client(rate_limit_enabled=False, rate_limit_auth_max_requests=1)
    for _ in range(4):
        assert client.post("/api/v1/auth/verify-phone", json={}).status_code == 422


def test_rate_limit_trusts_rightmost_forwarded_for_only_when_enabled() -> None:
    trusting = _client(
        rate_limit_auth_max_requests=1, rate_limit_trust_proxy_headers=True
    )
    first = {"x-forwarded-for": "1.2.3.4"}
    second = {"x-forwarded-for": "5.6.7.8"}
    assert trusting.post("/api/v1/auth/verify-phone", json={}, headers=first).status_code == 422
    assert trusting.post("/api/v1/auth/verify-phone", json={}, headers=first).status_code == 429
    # A different real client IP has its own bucket.
    assert trusting.post("/api/v1/auth/verify-phone", json={}, headers=second).status_code == 422
    # Spoofed earlier entries do not move the bucket: rightmost wins.
    spoofed = {"x-forwarded-for": "9.9.9.9, 1.2.3.4"}
    assert trusting.post("/api/v1/auth/verify-phone", json={}, headers=spoofed).status_code == 429

    untrusting = _client(rate_limit_auth_max_requests=1)
    assert untrusting.post("/api/v1/auth/verify-phone", json={}, headers=first).status_code == 422
    # Without trust, XFF is ignored and the socket IP bucket applies.
    assert untrusting.post("/api/v1/auth/verify-phone", json={}, headers=second).status_code == 429


def test_rate_limit_settings_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        Settings(rate_limit_auth_max_requests=0)
    with pytest.raises(ValidationError):
        Settings(rate_limit_window_seconds=0)
