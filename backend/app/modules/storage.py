"""Private object-storage presign interface (F4 document gap).

Default is fail-closed: with no provider configured, presigning
raises ``StorageNotConfigured`` (501 at the API) instead of inventing
URLs. ``S3CompatibleStorage`` implements the same contract against
any S3-compatible private bucket (Cloudflare R2 / Backblaze B2 /
AWS S3, chosen by env only — see
``yenkopa-storage-design-2026-12-27.md``). Endpoints and the
frontend contract do not change either way.

Storage keys are private: never return a public URL for rider
documents or proof photos. Presigned URLs are bearer credentials
until expiry — never log them.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)

UPLOAD_PURPOSES = ("PROOF_PHOTO", "RIDER_DOCUMENT", "CLAIM_EVIDENCE", "PACKAGE_PHOTO")

_PHOTO_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_DOCUMENT_MIME_TYPES = _PHOTO_MIME_TYPES | {"application/pdf"}

# Mime allowlist per purpose. Anything else is rejected before a URL
# is signed, so a presigned PUT can never be used to park HTML or an
# executable in the private bucket.
ALLOWED_MIME_TYPES: dict[str, frozenset[str]] = {
    "PROOF_PHOTO": _PHOTO_MIME_TYPES,
    "PACKAGE_PHOTO": _PHOTO_MIME_TYPES,
    "RIDER_DOCUMENT": _DOCUMENT_MIME_TYPES,
    "CLAIM_EVIDENCE": _DOCUMENT_MIME_TYPES,
}

# Canonical extension per allowed mime type. Keys carry only this
# extension — never the original filename, which can leak personal
# names ("Kwame_GhanaCard.jpg") into keys, logs and URLs.
_MIME_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}
_ALLOWED_EXTENSIONS = frozenset(_MIME_EXTENSIONS.values()) | {"jpeg"}

# Presigned URLs are bearer tokens; keep their lifetime in a sane
# band whatever the environment says.
MIN_PRESIGN_TTL_SECONDS = 60
MAX_PRESIGN_TTL_SECONDS = 3600
DEFAULT_PRESIGN_TTL_SECONDS = 900
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class StorageError(Exception):
    code = "STORAGE_ERROR"
    status_code = 422

    def __init__(self, message: str, *, provider_code: str | None = None,
                 provider_message: str | None = None,
                 provider_status: int | None = None) -> None:
        super().__init__(message)
        self.provider_code = provider_code
        self.provider_message = provider_message
        self.provider_status = provider_status


def _provider_error(exc: Exception) -> tuple[str, str, int | None]:
    """Exact provider code/message, sanitised (never credentials).

    Botocore ClientError carries response['Error']['Code'/'Message']
    and ResponseMetadata HTTPStatusCode. Other SDK/network errors
    fall back to the exception type name only -- str(exc) can carry
    endpoint/credential detail and is never surfaced.
    """
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error") or {}
        code = str(error.get("Code") or "").strip()[:80]
        message = " ".join(str(error.get("Message") or "").split())[:300]
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        if code:
            return code, message, status if isinstance(status, int) else None
    return type(exc).__name__, "", None


class StorageNotConfigured(StorageError):
    code = "STORAGE_NOT_CONFIGURED"
    status_code = 501


class StoragePresignFailed(StorageError):
    code = "STORAGE_PRESIGN_FAILED"
    status_code = 502


class StorageUploadRejected(StorageError):
    code = "STORAGE_UPLOAD_REJECTED"
    status_code = 502


class StorageUploadTooLarge(StorageError):
    code = "UPLOAD_TOO_LARGE"
    status_code = 413


@dataclass(frozen=True)
class PresignedUpload:
    storage_key: str
    upload_url: str
    method: str
    headers: dict
    expires_at: datetime


@dataclass(frozen=True)
class StoredUpload:
    storage_key: str
    mime_type: str
    size_bytes: int


@dataclass(frozen=True)
class StorageHealth:
    ok: bool
    bucket: str
    wrote: bool
    read: bool
    deleted: bool


@dataclass(frozen=True)
class PresignedDownload:
    download_url: str
    expires_at: datetime


class StorageProvider(Protocol):
    def presign_upload(
        self, *, purpose: str, filename: str, mime_type: str, owner_user_id: UUID
    ) -> PresignedUpload:
        """Return a short-lived PUT URL + the private key to record."""

    def presign_download(self, *, storage_key: str) -> PresignedDownload:
        """Return a short-lived GET URL for a private key."""

    def upload_object(self, *, purpose: str, filename: str, mime_type: str,
                      owner_user_id: UUID, body: bytes) -> StoredUpload:
        """Store bytes server-side; return the private key."""

    def health_check(self) -> StorageHealth:
        """Write/read/delete a tiny test object (admin diagnostic)."""


class PresignClient(Protocol):
    """The one boto3 S3-client method this module needs.

    Injectable so tests use a fake: no network, no credentials,
    deterministic URLs.
    """

    def generate_presigned_url(
        self, client_method: str, Params: dict, ExpiresIn: int
    ) -> str: ...

    def put_object(self, **kwargs) -> dict: ...

    def get_object(self, **kwargs) -> dict: ...

    def delete_object(self, **kwargs) -> dict: ...


class UnconfiguredStorage:
    """Fail-closed default until Abdul picks/configures a provider."""

    def presign_upload(self, **_kwargs) -> PresignedUpload:
        raise StorageNotConfigured(
            "Photo/document upload is not configured yet — "
            "no private storage provider is set up."
        )

    def presign_download(self, **_kwargs) -> PresignedDownload:
        raise StorageNotConfigured(
            "Document access is not configured yet — "
            "no private storage provider is set up."
        )

    def upload_object(self, **_kwargs) -> StoredUpload:
        raise StorageNotConfigured(
            "Photo/document upload is not configured yet — "
            "no private storage provider is set up."
        )

    def health_check(self) -> StorageHealth:
        raise StorageNotConfigured(
            "Storage is not configured yet — "
            "no private storage provider is set up."
        )


def clamp_presign_ttl(ttl_seconds: int | None) -> int:
    try:
        ttl = int(ttl_seconds)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        ttl = DEFAULT_PRESIGN_TTL_SECONDS
    return max(MIN_PRESIGN_TTL_SECONDS, min(MAX_PRESIGN_TTL_SECONDS, ttl))


def _normalise_mime_type(mime_type: str) -> str:
    return (mime_type or "").split(";", 1)[0].strip().lower()


def validate_upload(*, purpose: str, mime_type: str) -> str:
    """Return the normalised mime type or raise ``StorageError`` 422."""
    if purpose not in UPLOAD_PURPOSES:
        raise StorageError(f"Unknown upload purpose: {purpose!r}.")
    normalised = _normalise_mime_type(mime_type)
    if normalised not in ALLOWED_MIME_TYPES[purpose]:
        allowed = ", ".join(sorted(ALLOWED_MIME_TYPES[purpose]))
        raise StorageError(
            f"Mime type {normalised or '(empty)'!r} is not allowed for "
            f"{purpose}; allowed: {allowed}."
        )
    return normalised


def _extension_for(*, filename: str, mime_type: str | None) -> str:
    normalised = _normalise_mime_type(mime_type or "")
    if normalised in _MIME_EXTENSIONS:
        return _MIME_EXTENSIONS[normalised]
    # No (known) mime type: keep only a sanitised, allowlisted
    # extension from the filename — never any other part of it.
    suffix = (filename or "").rsplit(".", 1)[-1].strip().lower() if "." in (filename or "") else ""
    suffix = "".join(c for c in suffix if c.isalnum())
    if suffix in _ALLOWED_EXTENSIONS:
        return "jpg" if suffix == "jpeg" else suffix
    return "bin"


def new_storage_key(
    *,
    purpose: str,
    owner_user_id: UUID,
    filename: str = "",
    mime_type: str | None = None,
) -> str:
    """Private, unguessable, extension-only key.

    Layout: ``{purpose}/{owner_user_id}/{uuid4}.{ext}``. The original
    filename contributes nothing but (at most) an allowlisted
    extension, so path separators, spaces or unicode in it cannot
    escape the prefix or leak into the key.
    """
    if purpose not in UPLOAD_PURPOSES:
        raise StorageError(f"Unknown upload purpose: {purpose!r}.")
    extension = _extension_for(filename=filename, mime_type=mime_type)
    return f"{purpose.lower()}/{owner_user_id}/{uuid4()}.{extension}"


def _validate_storage_key(storage_key: str) -> str:
    key = (storage_key or "").strip()
    if (
        not key
        or key.startswith("/")
        or "://" in key
        or "\\" in key
        or any(part in ("", ".", "..") for part in key.split("/"))
    ):
        raise StorageError("A valid private object-storage key is required.")
    return key


class S3CompatibleStorage:
    """Presigned PUT/GET against a private S3-compatible bucket.

    Signing is offline (SigV4); presigning makes no network call.
    Authorisation — who may upload/download which key — stays with
    the calling endpoint/service; this class only validates the
    upload shape and signs.
    """

    def __init__(
        self,
        *,
        client: PresignClient,
        bucket: str,
        presign_ttl_seconds: int | None = DEFAULT_PRESIGN_TTL_SECONDS,
    ) -> None:
        self._client = client
        self._bucket = bucket
        self._ttl = clamp_presign_ttl(presign_ttl_seconds)

    def _sign(self, client_method: str, params: dict) -> str:
        try:
            return self._client.generate_presigned_url(
                client_method, Params=params, ExpiresIn=self._ttl
            )
        except Exception as exc:
            code, message, status = _provider_error(exc)
            logger.warning(
                "Storage presign failed provider_code=%s status=%s message=%s",
                code, status, message)
            raise StoragePresignFailed(
                "Could not create a private storage URL. Please retry.",
                provider_code=code, provider_message=message or None,
                provider_status=status) from None

    def presign_upload(
        self, *, purpose: str, filename: str, mime_type: str, owner_user_id: UUID
    ) -> PresignedUpload:
        normalised = validate_upload(purpose=purpose, mime_type=mime_type)
        storage_key = new_storage_key(
            purpose=purpose,
            owner_user_id=owner_user_id,
            filename=filename,
            mime_type=normalised,
        )
        # ContentType is part of the signature: the client must send
        # exactly this header or the PUT is rejected, which also
        # binds the declared type. (A presigned PUT cannot enforce a
        # max size; post-upload HEAD verification is a follow-up.)
        upload_url = self._sign(
            "put_object",
            {"Bucket": self._bucket, "Key": storage_key, "ContentType": normalised},
        )
        return PresignedUpload(
            storage_key=storage_key,
            upload_url=upload_url,
            method="PUT",
            headers={"Content-Type": normalised},
            expires_at=datetime.now(UTC) + timedelta(seconds=self._ttl),
        )

    def upload_object(self, *, purpose: str, filename: str, mime_type: str,
                      owner_user_id: UUID, body: bytes) -> StoredUpload:
        normalised = validate_upload(purpose=purpose, mime_type=mime_type)
        if not body:
            raise StorageError("The uploaded file is empty.")
        if len(body) > MAX_UPLOAD_BYTES:
            raise StorageUploadTooLarge("File is larger than 10 MB.")
        storage_key = new_storage_key(
            purpose=purpose, owner_user_id=owner_user_id,
            filename=filename, mime_type=normalised)
        try:
            self._client.put_object(
                Bucket=self._bucket, Key=storage_key, Body=body,
                ContentType=normalised, ContentLength=len(body))
        except Exception as exc:
            code, message, status = _provider_error(exc)
            logger.warning(
                "Storage upload rejected bucket=%s provider_code=%s "
                "status=%s message=%s",
                self._bucket, code, status, message)
            raise StorageUploadRejected(
                "Storage rejected the upload. Please retry; "
                "if it persists, contact support.",
                provider_code=code, provider_message=message or None,
                provider_status=status) from None
        return StoredUpload(storage_key, normalised, len(body))

    def health_check(self) -> StorageHealth:
        """Write/read/delete a tiny object; exact provider code on failure."""
        key = f"healthcheck/{uuid4()}.txt"
        body = b"yenkopa-storage-health"
        wrote = read = deleted = False
        try:
            self._client.put_object(
                Bucket=self._bucket, Key=key, Body=body,
                ContentType="text/plain", ContentLength=len(body))
            wrote = True
            got = self._client.get_object(Bucket=self._bucket, Key=key)
            read = got["Body"].read() == body
            if not read:
                raise StorageUploadRejected(
                    "Storage health check read back different bytes.",
                    provider_code="HEALTH_READ_MISMATCH")
        except StorageError:
            raise
        except Exception as exc:
            code, message, status = _provider_error(exc)
            logger.warning(
                "Storage health check failed bucket=%s wrote=%s read=%s "
                "provider_code=%s status=%s message=%s",
                self._bucket, wrote, read, code, status, message)
            raise StorageUploadRejected(
                "Storage health check failed.",
                provider_code=code, provider_message=message or None,
                provider_status=status) from None
        finally:
            if wrote:
                try:
                    self._client.delete_object(Bucket=self._bucket, Key=key)
                    deleted = True
                except Exception as exc:  # cleanup best-effort, logged
                    code, message, status = _provider_error(exc)
                    logger.warning(
                        "Storage health cleanup failed bucket=%s "
                        "provider_code=%s status=%s message=%s",
                        self._bucket, code, status, message)
        return StorageHealth(True, self._bucket, wrote, read, deleted)

    def presign_download(self, *, storage_key: str) -> PresignedDownload:
        key = _validate_storage_key(storage_key)
        download_url = self._sign(
            "get_object", {"Bucket": self._bucket, "Key": key}
        )
        return PresignedDownload(
            download_url=download_url,
            expires_at=datetime.now(UTC) + timedelta(seconds=self._ttl),
        )


def _clean(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _endpoint_is_allowed(endpoint_url: str) -> bool:
    parsed = urlparse(endpoint_url)
    if parsed.scheme == "https" and parsed.netloc:
        return True
    # Plain HTTP only for a local dev/test endpoint (e.g. MinIO).
    return parsed.scheme == "http" and parsed.hostname in (
        "localhost",
        "127.0.0.1",
        "::1",
    )


def _build_s3_client(settings, *, endpoint_url: str, region: str):
    """Lazy-import boto3 so unconfigured deployments never pay for it.

    Returns ``None`` (fail closed) if the SDK is missing or the
    client cannot be constructed.
    """
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        logger.warning(
            "STORAGE_PROVIDER=s3 but boto3 is not installed; "
            "storage stays unconfigured (501)."
        )
        return None
    try:
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region,
            aws_access_key_id=_clean(getattr(settings, "storage_access_key_id", None)),
            aws_secret_access_key=_clean(
                getattr(settings, "storage_secret_access_key", None)
            ),
            config=Config(
                signature_version="s3v4",
                # boto3 >=1.36 defaults to adding CRC32 checksum
                # params/headers to presigned PUTs; R2 rejects those
                # browser uploads. Only send/validate checksums when
                # an operation explicitly requires one.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                s3={
                    "addressing_style": (
                        "path"
                        if getattr(settings, "storage_force_path_style", False)
                        else "virtual"
                    )
                },
            ),
        )
    except Exception as exc:
        logger.warning(
            "Could not construct S3 storage client (%s); "
            "storage stays unconfigured (501).",
            type(exc).__name__,
        )
        return None


def get_storage_provider(settings, *, client: PresignClient | None = None) -> StorageProvider:
    """Build the configured provider, failing closed (501) otherwise.

    ``client`` is an injection seam for tests; production callers
    leave it ``None`` and the boto3 client is built from settings.
    Missing/invalid configuration logs the *names* of the offending
    env vars, never their values.
    """
    provider = _clean(getattr(settings, "storage_provider", "none")).lower() or "none"
    if provider in ("none", "unconfigured"):
        return UnconfiguredStorage()
    if provider != "s3":
        # A named provider without an implementation must still fail
        # closed, never fall back to public URLs.
        logger.warning(
            "Unknown STORAGE_PROVIDER %r; storage stays unconfigured (501).",
            provider,
        )
        return UnconfiguredStorage()

    bucket = _clean(getattr(settings, "storage_bucket", None))
    access_key_id = _clean(getattr(settings, "storage_access_key_id", None))
    secret_access_key = _clean(getattr(settings, "storage_secret_access_key", None))
    endpoint_url = _clean(getattr(settings, "storage_endpoint_url", None))
    region = _clean(getattr(settings, "storage_region", None)) or "auto"

    # Endpoint is optional (AWS S3 derives it from the region) but,
    # when set, must be HTTPS — or HTTP on localhost for local dev.
    problems = []
    if not bucket:
        problems.append("STORAGE_BUCKET")
    if not access_key_id:
        problems.append("STORAGE_ACCESS_KEY_ID")
    if not secret_access_key:
        problems.append("STORAGE_SECRET_ACCESS_KEY")
    if endpoint_url and not _endpoint_is_allowed(endpoint_url):
        problems.append("STORAGE_ENDPOINT_URL (must be https://)")
    if problems:
        logger.warning(
            "STORAGE_PROVIDER=s3 but storage config is incomplete/invalid: %s; "
            "storage stays unconfigured (501).",
            ", ".join(problems),
        )
        return UnconfiguredStorage()

    if client is None:
        client = _build_s3_client(settings, endpoint_url=endpoint_url, region=region)
        if client is None:
            return UnconfiguredStorage()
    return S3CompatibleStorage(
        client=client,
        bucket=bucket,
        presign_ttl_seconds=getattr(settings, "storage_presign_ttl_seconds", None),
    )
