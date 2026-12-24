"""Private object-storage presign interface (F4 document gap).

No storage provider is configured yet, so presigning fails closed
with ``StorageNotConfigured`` (501 at the API) instead of inventing
URLs. When a provider (S3-compatible) is chosen, implement
``StorageProvider`` behind ``get_storage_provider`` — endpoints and
the frontend contract do not change. Storage keys are private:
never return a public URL for rider documents or proof photos.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

UPLOAD_PURPOSES = ("PROOF_PHOTO", "RIDER_DOCUMENT", "CLAIM_EVIDENCE", "PACKAGE_PHOTO")


class StorageError(Exception):
    code = "STORAGE_ERROR"
    status_code = 422


class StorageNotConfigured(StorageError):
    code = "STORAGE_NOT_CONFIGURED"
    status_code = 501


@dataclass(frozen=True)
class PresignedUpload:
    storage_key: str
    upload_url: str
    method: str
    headers: dict
    expires_at: datetime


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


def new_storage_key(*, purpose: str, owner_user_id: UUID, filename: str) -> str:
    """Private, unguessable key layout a real provider should use."""
    safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in filename)[-80:]
    return f"{purpose.lower()}/{owner_user_id}/{uuid4()}-{safe or 'file'}"


def get_storage_provider(settings) -> StorageProvider:
    provider = (getattr(settings, "storage_provider", "none") or "none").lower()
    if provider in ("", "none", "unconfigured"):
        return UnconfiguredStorage()
    # A named provider without an implementation must still fail
    # closed, never fall back to public URLs.
    return UnconfiguredStorage()
