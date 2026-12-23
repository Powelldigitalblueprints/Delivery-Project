from uuid import uuid4

import pytest

from app.modules.identity.tokens import InvalidTokenError, TokenService


def test_token_pair_contains_access_and_refresh_tokens() -> None:
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")
    user_id = uuid4()
    session_id = uuid4()

    pair = service.issue_pair(user_id, session_id)
    claims = service.decode_access_token(pair.access_token)

    assert claims["sub"] == str(user_id)
    assert claims["sid"] == str(session_id)
    assert claims["typ"] == "access"
    assert pair.refresh_token
    assert pair.token_type == "bearer"
    assert pair.access_expires_at < pair.refresh_expires_at


def test_access_token_rejects_wrong_signing_key() -> None:
    pair = TokenService("first-signing-secret-that-is-at-least-32-bytes").issue_pair(
        uuid4(), uuid4()
    )
    verifier = TokenService("second-signing-secret-that-is-at-least-32-bytes")

    with pytest.raises(InvalidTokenError):
        verifier.decode_access_token(pair.access_token)


def test_access_token_rejects_invalid_token() -> None:
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")
    with pytest.raises(InvalidTokenError):
        service.decode_access_token("not-a-jwt")


def test_jwt_secret_must_be_long_enough() -> None:
    with pytest.raises(ValueError):
        TokenService("weak-secret")


def test_token_lifetimes_must_be_positive() -> None:
    with pytest.raises(ValueError):
        TokenService("test-signing-secret-that-is-at-least-32-bytes", access_token_minutes=0)


def test_refresh_token_hash_is_one_way_and_stable() -> None:
    service = TokenService("test-signing-secret-that-is-at-least-32-bytes")
    token = "opaque-random-refresh-token"
    token_hash = service.hash_refresh_token(token)

    assert token_hash == service.hash_refresh_token(token)
    assert token_hash != token
