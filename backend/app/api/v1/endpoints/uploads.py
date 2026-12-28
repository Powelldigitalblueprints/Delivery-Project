"""Presigned private-upload endpoint (F4/F3 storage gap).

Contract is live; with no storage provider configured it fails
closed 501 STORAGE_NOT_CONFIGURED rather than faking a key. When a
provider is configured the same call returns a short-lived PUT URL
and the private storage_key to record on the document/proof payload.
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.dependencies import (
    PERMISSION_DELIVERIES_OPS,
    get_current_user,
    require_permission,
)
from app.modules.identity.models import User
from app.modules.storage import StorageError, get_storage_provider

router = APIRouter(prefix="/uploads", tags=["uploads"])


def _storage_http_error(error: StorageError) -> HTTPException:
    detail: dict = {"code": error.code, "detail": str(error)}
    if error.provider_code:
        detail["provider_code"] = error.provider_code
    if error.provider_message:
        detail["provider_message"] = error.provider_message
    if error.provider_status:
        detail["provider_status"] = error.provider_status
    return HTTPException(status_code=error.status_code, detail=detail)


class PresignUploadRequest(BaseModel):
    purpose: Literal[
        "PROOF_PHOTO", "RIDER_DOCUMENT", "CLAIM_EVIDENCE", "PACKAGE_PHOTO"
    ]
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=3, max_length=100)


class PresignUploadResponse(BaseModel):
    storage_key: str
    upload_url: str
    method: str
    headers: dict
    expires_at: datetime


@router.post("/presign", response_model=PresignUploadResponse)
def presign_upload(
    payload: PresignUploadRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PresignUploadResponse:
    del db  # auth only; nothing persisted until the key is recorded
    provider = get_storage_provider(get_settings())
    try:
        presigned = provider.presign_upload(
            purpose=payload.purpose,
            filename=payload.filename,
            mime_type=payload.mime_type,
            owner_user_id=current_user.id,
        )
    except StorageError as error:
        raise _storage_http_error(error) from error
    return PresignUploadResponse(
        storage_key=presigned.storage_key,
        upload_url=presigned.upload_url,
        method=presigned.method,
        headers=presigned.headers,
        expires_at=presigned.expires_at,
    )


class UploadResponse(BaseModel):
    storage_key: str
    mime_type: str
    size_bytes: int


@router.post("", response_model=UploadResponse, status_code=201)
async def upload_file(
    purpose: Literal[
        "PROOF_PHOTO", "RIDER_DOCUMENT", "CLAIM_EVIDENCE", "PACKAGE_PHOTO"
    ] = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> UploadResponse:
    """Server-side upload proxy: browser -> API -> private storage.

    Avoids presigned-PUT CORS/signature failures in browsers. The
    storage key is returned only after PutObject succeeds.
    """
    from app.modules.storage import MAX_UPLOAD_BYTES

    body = bytearray()
    while chunk := await file.read(1024 * 1024):
        body.extend(chunk)
        if len(body) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail={"code": "UPLOAD_TOO_LARGE",
                        "detail": "File is larger than 10 MB."})
    provider = get_storage_provider(get_settings())
    try:
        stored = provider.upload_object(
            purpose=purpose, filename=file.filename or "upload",
            mime_type=file.content_type or "", owner_user_id=current_user.id,
            body=bytes(body))
    except StorageError as error:
        raise _storage_http_error(error) from error
    return UploadResponse(storage_key=stored.storage_key,
                          mime_type=stored.mime_type,
                          size_bytes=stored.size_bytes)


class StorageHealthResponse(BaseModel):
    ok: bool
    bucket: str
    wrote: bool
    read: bool
    deleted: bool


@router.post("/admin/storage-health", response_model=StorageHealthResponse)
def storage_health(
    _admin: User = Depends(require_permission(PERMISSION_DELIVERIES_OPS)),
) -> StorageHealthResponse:
    """Admin-only: write/read/delete a tiny object, exact provider code."""
    provider = get_storage_provider(get_settings())
    try:
        health = provider.health_check()
    except StorageError as error:
        raise _storage_http_error(error) from error
    return StorageHealthResponse(
        ok=health.ok, bucket=health.bucket, wrote=health.wrote,
        read=health.read, deleted=health.deleted)
