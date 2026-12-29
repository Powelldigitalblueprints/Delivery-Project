"""FCM (Firebase Cloud Messaging) device tokens + HTTP v1 sender.

Fail-closed, mirroring Web Push: with FCM_PROJECT_ID or
FCM_SERVICE_ACCOUNT_JSON unset, ``fcm_configured`` is False, the
register endpoint answers 503, event helpers enqueue no FCM rows and
the worker never attempts an FCM send. Credentials come from env
only (Abdul pastes the service-account JSON into Render himself);
nothing here logs the JSON, the private key, access tokens or
device tokens.

Sending uses the FCM HTTP v1 API with a short-lived OAuth2 access
token minted from the service account (RS256 JWT bearer grant,
signed with ``cryptography`` — already a dependency, so no
google-auth/firebase-admin package is added). The HTTP transport is
injectable so tests never touch the network.
"""

import base64
import hashlib
import json
import logging
import time
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.push.models import DEVICE_PLATFORMS, DeviceToken

logger = logging.getLogger(__name__)

MAX_DEVICE_TOKENS_PER_USER = 10
_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"


class FcmError(Exception):
    code = "FCM_ERROR"
    status_code = 422


class FcmNotConfigured(FcmError):
    code = "FCM_NOT_CONFIGURED"
    status_code = 503


class InvalidDeviceToken(FcmError):
    code = "INVALID_DEVICE_TOKEN"
    status_code = 422


class DeviceTokenLimit(FcmError):
    code = "DEVICE_TOKEN_LIMIT"
    status_code = 409


class FcmSendError(Exception):
    """One FCM send attempt failed.

    ``error_code`` is FCM's machine code (e.g. ``UNREGISTERED`` when
    the app was uninstalled / the token rotated away — the caller
    prunes the token). Never carries the token itself.
    """

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code

    @property
    def unregistered(self) -> bool:
        return self.error_code == "UNREGISTERED" or self.status_code == 404


class FcmSender(Protocol):
    def send(
        self,
        *,
        token: str,
        title: str,
        body: str,
        data: dict[str, str],
        ttl_seconds: int,
        urgency: str,
    ) -> None:
        """Send one FCM message or raise FcmSendError."""


def fcm_configured(settings) -> bool:
    return bool(
        getattr(settings, "fcm_project_id", None)
        and getattr(settings, "fcm_service_account_json", None)
    )


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_device_token(token: str, platform: str) -> tuple[str, str]:
    value = token.strip()
    if not value or len(value) > 4096 or any(c.isspace() for c in value):
        raise InvalidDeviceToken("Device token is invalid")
    if platform not in DEVICE_PLATFORMS:
        raise InvalidDeviceToken("Platform must be android or ios")
    return value, platform


def upsert_device_token(
    db: Session,
    *,
    user_id: UUID,
    token: str,
    platform: str,
    now: datetime | None = None,
) -> DeviceToken:
    """Store/refresh one native device for the signed-in user.

    The token is the device identity: if another user signed in on
    the same phone, the device moves to the current user.
    """
    now = now or datetime.now(UTC)
    token, platform = validate_device_token(token, platform)
    digest = token_hash(token)
    existing = db.scalar(
        select(DeviceToken).where(DeviceToken.token_hash == digest)
    )
    if existing is not None:
        existing.user_id = user_id
        existing.platform = platform
        existing.token = token
        existing.last_seen_at = now
        existing.updated_at = now
        db.flush()
        return existing
    owned = db.scalars(
        select(DeviceToken.id).where(DeviceToken.user_id == user_id)
    ).all()
    if len(owned) >= MAX_DEVICE_TOKENS_PER_USER:
        raise DeviceTokenLimit(
            "Too many registered devices; turn notifications off on an "
            "old device first"
        )
    row = DeviceToken(
        id=uuid4(),
        user_id=user_id,
        platform=platform,
        token=token,
        token_hash=digest,
        created_at=now,
        updated_at=now,
        last_seen_at=now,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        winner = db.scalar(
            select(DeviceToken).where(DeviceToken.token_hash == digest)
        )
        if winner is None:
            raise
        winner.user_id = user_id
        winner.platform = platform
        winner.last_seen_at = now
        winner.updated_at = now
        db.flush()
        return winner
    return row


def delete_device_token(db: Session, *, user_id: UUID, token: str) -> bool:
    """Remove this user's device token. Idempotent."""
    row = db.scalar(
        select(DeviceToken).where(
            DeviceToken.token_hash == token_hash(token.strip()),
            DeviceToken.user_id == user_id,
        )
    )
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def build_service_account_jwt(
    service_account: dict, *, now: int | None = None
) -> str:
    """RS256 JWT for the OAuth2 JWT-bearer grant (FCM scope)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    issued = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {
        "iss": service_account["client_email"],
        "scope": _FCM_SCOPE,
        "aud": service_account.get("token_uri") or _DEFAULT_TOKEN_URI,
        "iat": issued,
        "exp": issued + 3600,
    }
    signing_input = ".".join(
        _b64url(json.dumps(part, separators=(",", ":")).encode("utf-8"))
        for part in (header, claims)
    )
    private_key = serialization.load_pem_private_key(
        service_account["private_key"].encode("utf-8"), password=None
    )
    signature = private_key.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{signing_input}.{_b64url(signature)}"


class HttpFcmSender:
    """FCM HTTP v1 sender. ``transport`` is injectable for tests:

    callable(method, url, headers, json_body) -> (status, json_dict)
    """

    def __init__(self, settings, transport=None, timeout_seconds: float = 10.0):
        if not fcm_configured(settings):
            raise FcmNotConfigured("FCM is not configured")
        self._project_id = settings.fcm_project_id
        # Parsed once; never logged or repr'd.
        self._service_account = json.loads(settings.fcm_service_account_json)
        self._transport = transport or self._httpx_transport
        self._timeout = timeout_seconds
        self._access_token: str | None = None
        self._access_token_expires_at = 0.0

    def __repr__(self) -> str:  # keep credentials out of logs
        return f"HttpFcmSender(project_id={self._project_id!r})"

    def _httpx_transport(self, method, url, headers, json_body):
        import httpx

        # OAuth token exchange is form-encoded; FCM send is JSON.
        if headers.get("Content-Type", "").startswith(
            "application/x-www-form-urlencoded"
        ):
            response = httpx.request(
                method, url, headers=headers, data=json_body,
                timeout=self._timeout,
            )
        else:
            response = httpx.request(
                method, url, headers=headers, json=json_body,
                timeout=self._timeout,
            )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        return response.status_code, payload if isinstance(payload, dict) else {}

    def _bearer(self) -> str:
        now = time.time()
        if self._access_token and now < self._access_token_expires_at - 60:
            return self._access_token
        token_uri = self._service_account.get("token_uri") or _DEFAULT_TOKEN_URI
        try:
            assertion = build_service_account_jwt(self._service_account)
            status, payload = self._transport(
                "POST",
                token_uri,
                {"Content-Type": "application/x-www-form-urlencoded"},
                {
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
        except FcmSendError:
            raise
        except Exception as exc:  # signing / network / DNS
            raise FcmSendError(f"FCM auth failed: {type(exc).__name__}") from exc
        access_token = payload.get("access_token")
        if status != 200 or not isinstance(access_token, str) or not access_token:
            raise FcmSendError(
                "FCM auth rejected", status_code=status if status else None
            )
        self._access_token = access_token
        try:
            expires_in = float(payload.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600.0
        self._access_token_expires_at = now + expires_in
        return access_token

    def send(self, *, token, title, body, data, ttl_seconds, urgency) -> None:
        message = {
            "token": token,
            "notification": {"title": title, "body": body},
            # Data values must be strings; url is a same-site path the
            # app validates again before navigating (safeNativeUrl).
            "data": {str(k): str(v) for k, v in data.items()},
            "android": {
                "priority": "HIGH" if urgency == "high" else "NORMAL",
                "ttl": f"{max(0, int(ttl_seconds))}s",
            },
        }
        url = (
            "https://fcm.googleapis.com/v1/projects/"
            f"{self._project_id}/messages:send"
        )
        try:
            status, payload = self._transport(
                "POST",
                url,
                {
                    "Authorization": f"Bearer {self._bearer()}",
                    "Content-Type": "application/json",
                },
                {"message": message},
            )
        except FcmSendError:
            raise
        except Exception as exc:  # network, DNS, ...
            raise FcmSendError(type(exc).__name__) from exc
        if status == 200:
            return
        if status in (401, 403):
            self._access_token = None  # force re-mint on the retry
        error_code = None
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            details = error.get("details")
            if isinstance(details, list):
                for detail in details:
                    if isinstance(detail, dict) and detail.get("errorCode"):
                        error_code = str(detail["errorCode"])
                        break
            if error_code is None and error.get("status"):
                error_code = str(error["status"])
        raise FcmSendError(
            f"FCM rejected the message ({status})",
            status_code=status,
            error_code=error_code,
        )
