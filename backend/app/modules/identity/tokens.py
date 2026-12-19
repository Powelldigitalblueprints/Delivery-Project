"""Short-lived access tokens and rotating opaque refresh-token primitives."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str
    token_type: str
    access_expires_at: datetime
    refresh_expires_at: datetime


class InvalidTokenError(ValueError):
    """Raised when an access or refresh token is invalid."""


class TokenService:
    """Issue and verify tokens using a configured application signing secret."""

    issuer = "project-delivery"

    def __init__(
        self,
        secret_key: str,
        *,
        access_token_minutes: int = 15,
        refresh_token_days: int = 30,
    ) -> None:
        if len(secret_key.encode()) < 32:
            raise ValueError("JWT secret must contain at least 32 bytes")
        if access_token_minutes < 1 or refresh_token_days < 1:
            raise ValueError("Token lifetimes must be positive")
        self._secret_key = secret_key
        self.access_token_minutes = access_token_minutes
        self.refresh_token_days = refresh_token_days

    def issue_pair(self, user_id: UUID, session_id: UUID) -> TokenPair:
        now = datetime.now(UTC)
        access_expiry = now + timedelta(minutes=self.access_token_minutes)
        refresh_expiry = now + timedelta(days=self.refresh_token_days)
        claims = {
            "iss": self.issuer,
            "sub": str(user_id),
            "sid": str(session_id),
            "typ": "access",
            "iat": now,
            "exp": access_expiry,
            "jti": secrets.token_urlsafe(18),
        }
        access_token = jwt.encode(claims, self._secret_key, algorithm="HS256")
        return TokenPair(
            access_token=access_token,
            refresh_token=secrets.token_urlsafe(48),
            token_type="bearer",
            access_expires_at=access_expiry,
            refresh_expires_at=refresh_expiry,
        )

    def decode_access_token(self, token: str) -> dict[str, object]:
        try:
            claims = jwt.decode(
                token,
                self._secret_key,
                algorithms=["HS256"],
                issuer=self.issuer,
                options={"require": ["iss", "sub", "sid", "typ", "iat", "exp", "jti"]},
            )
        except jwt.InvalidTokenError as exc:
            raise InvalidTokenError("Invalid or expired access token") from exc
        if claims.get("typ") != "access":
            raise InvalidTokenError("Invalid token type")
        try:
            UUID(str(claims["sub"]))
            UUID(str(claims["sid"]))
        except (KeyError, ValueError) as exc:
            raise InvalidTokenError("Invalid token subject or session") from exc
        return claims

    @staticmethod
    def hash_refresh_token(token: str) -> str:
        if not token:
            raise InvalidTokenError("Refresh token is required")
        return hashlib.sha256(token.encode()).hexdigest()
