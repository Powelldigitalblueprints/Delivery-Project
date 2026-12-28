"""S3-compatible private storage: fake client only.

No network, no real credentials: the fake records signing calls and
returns deterministic URLs. Real provider/bucket/keys are Abdul's
later decision (design note 2026-12-27); until env config is
complete, storage must fail closed 501.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.modules.storage import (
    MAX_PRESIGN_TTL_SECONDS,
    MAX_UPLOAD_BYTES,
    MIN_PRESIGN_TTL_SECONDS,
    S3CompatibleStorage,
    StorageError,
    StorageNotConfigured,
    StoragePresignFailed,
    StorageUploadRejected,
    StorageUploadTooLarge,
    UnconfiguredStorage,
    clamp_presign_ttl,
    get_storage_provider,
    new_storage_key,
)

OWNER = uuid4()
SECRET = "fake-secret-value-must-never-appear"


class FakePresignClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict, int]] = []
        self.put_calls: list[dict] = []
        self.fail = fail

    def generate_presigned_url(self, client_method, Params, ExpiresIn):
        self.calls.append((client_method, dict(Params), ExpiresIn))
        if self.fail:
            raise RuntimeError(f"boom {SECRET}")
        return f"https://storage.example.test/{Params['Key']}?sig=fake"

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)
        if self.fail:
            raise RuntimeError(f"boom {SECRET}")
        return {"ETag": "fake"}


def make_settings(**overrides):
    values = {
        "storage_provider": "none",
        "storage_bucket": None,
        "storage_endpoint_url": None,
        "storage_region": "auto",
        "storage_access_key_id": None,
        "storage_secret_access_key": None,
        "storage_presign_ttl_seconds": 900,
        "storage_force_path_style": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def s3_settings(**overrides):
    values = {
        "storage_provider": "s3",
        "storage_bucket": "yenkopa-private-test",
        "storage_endpoint_url": "https://acct.r2.cloudflarestorage.com",
        "storage_access_key_id": "fake-access-key-id",
        "storage_secret_access_key": SECRET,
    }
    values.update(overrides)
    return make_settings(**values)


def make_storage(client=None, **kwargs):
    return S3CompatibleStorage(
        client=client or FakePresignClient(),
        bucket="yenkopa-private-test",
        **kwargs,
    )


# --- fail closed -----------------------------------------------------


@pytest.mark.parametrize("provider", ["none", "", "unconfigured", "gcs", "public-urls"])
def test_unconfigured_and_unknown_providers_fail_closed(provider) -> None:
    storage = get_storage_provider(make_settings(storage_provider=provider))
    assert isinstance(storage, UnconfiguredStorage)
    with pytest.raises(StorageNotConfigured) as upload_error:
        storage.presign_upload(
            purpose="PROOF_PHOTO",
            filename="door.jpg",
            mime_type="image/jpeg",
            owner_user_id=OWNER,
        )
    assert upload_error.value.status_code == 501
    assert upload_error.value.code == "STORAGE_NOT_CONFIGURED"
    with pytest.raises(StorageNotConfigured):
        storage.presign_download(storage_key="proof_photo/x/y.jpg")


@pytest.mark.parametrize(
    "missing",
    ["storage_bucket", "storage_access_key_id", "storage_secret_access_key"],
)
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_partial_s3_config_fails_closed_without_leaking_secrets(
    missing, blank, caplog
) -> None:
    settings = s3_settings(**{missing: blank})
    with caplog.at_level(logging.WARNING, logger="app.modules.storage"):
        storage = get_storage_provider(settings, client=FakePresignClient())
    assert isinstance(storage, UnconfiguredStorage)
    assert SECRET not in caplog.text
    assert "fake-access-key-id" not in caplog.text
    # The missing var is named so Abdul can fix config; values never are.
    assert missing.upper() in caplog.text


def test_non_https_remote_endpoint_fails_closed(caplog) -> None:
    settings = s3_settings(storage_endpoint_url="http://storage.example.test")
    with caplog.at_level(logging.WARNING, logger="app.modules.storage"):
        storage = get_storage_provider(settings, client=FakePresignClient())
    assert isinstance(storage, UnconfiguredStorage)
    assert "STORAGE_ENDPOINT_URL" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://acct.r2.cloudflarestorage.com",
        "https://s3.eu-central-003.backblazeb2.com",
        "http://localhost:9000",
        "http://127.0.0.1:9000",
        None,  # AWS: endpoint derived from region
        "",
    ],
)
def test_allowed_endpoints_build_s3_storage(endpoint) -> None:
    storage = get_storage_provider(
        s3_settings(storage_endpoint_url=endpoint), client=FakePresignClient()
    )
    assert isinstance(storage, S3CompatibleStorage)


# --- presign behaviour -------------------------------------------------


def test_upload_presign_binds_bucket_key_and_content_type() -> None:
    client = FakePresignClient()
    storage = make_storage(client, presign_ttl_seconds=900)
    before = datetime.now(UTC)
    presigned = storage.presign_upload(
        purpose="PROOF_PHOTO",
        filename="Kwame GhanaCard front.jpg",
        mime_type="image/jpeg",
        owner_user_id=OWNER,
    )
    after = datetime.now(UTC)

    assert presigned.method == "PUT"
    assert presigned.headers == {"Content-Type": "image/jpeg"}
    assert presigned.storage_key.startswith(f"proof_photo/{OWNER}/")
    assert re.fullmatch(
        rf"proof_photo/{OWNER}/[0-9a-f-]{{36}}\.jpg", presigned.storage_key
    )
    assert "Kwame" not in presigned.storage_key
    assert "GhanaCard" not in presigned.storage_key
    assert before + timedelta(seconds=900) <= presigned.expires_at
    assert presigned.expires_at <= after + timedelta(seconds=900)

    assert client.calls == [
        (
            "put_object",
            {
                "Bucket": "yenkopa-private-test",
                "Key": presigned.storage_key,
                "ContentType": "image/jpeg",
            },
            900,
        )
    ]


def test_download_presign_signs_exact_key() -> None:
    client = FakePresignClient()
    storage = make_storage(client, presign_ttl_seconds=300)
    key = f"rider_document/{OWNER}/{'a' * 36}.pdf"
    presigned = storage.presign_download(storage_key=key)
    assert client.calls == [
        ("get_object", {"Bucket": "yenkopa-private-test", "Key": key}, 300)
    ]
    assert presigned.download_url.endswith(f"{key}?sig=fake")
    assert presigned.expires_at <= datetime.now(UTC) + timedelta(seconds=300)


@pytest.mark.parametrize(
    "key",
    ["", "  ", "/proof_photo/x.jpg", "../secret.jpg", "a/../b.jpg",
     "https://example.test/x.jpg", "a//b.jpg", "a\\b.jpg"],
)
def test_download_rejects_non_private_keys(key) -> None:
    client = FakePresignClient()
    with pytest.raises(StorageError) as error:
        make_storage(client).presign_download(storage_key=key)
    assert error.value.status_code == 422
    assert client.calls == []


# --- validation --------------------------------------------------------


@pytest.mark.parametrize(
    ("purpose", "mime_type"),
    [
        ("PROOF_PHOTO", "application/pdf"),
        ("PACKAGE_PHOTO", "text/html"),
        ("RIDER_DOCUMENT", "application/x-msdownload"),
        ("CLAIM_EVIDENCE", "image/gif"),
        ("PROOF_PHOTO", ""),
        ("NOT_A_PURPOSE", "image/jpeg"),
    ],
)
def test_disallowed_purpose_or_mime_rejected_before_signing(purpose, mime_type) -> None:
    client = FakePresignClient()
    with pytest.raises(StorageError) as error:
        make_storage(client).presign_upload(
            purpose=purpose,
            filename="file.jpg",
            mime_type=mime_type,
            owner_user_id=OWNER,
        )
    assert error.value.status_code == 422
    assert client.calls == []


@pytest.mark.parametrize(
    ("purpose", "mime_type", "extension"),
    [
        ("PROOF_PHOTO", "image/png", "png"),
        ("PACKAGE_PHOTO", "image/webp", "webp"),
        ("RIDER_DOCUMENT", "application/pdf", "pdf"),
        ("CLAIM_EVIDENCE", "image/jpeg", "jpg"),
        ("RIDER_DOCUMENT", "IMAGE/JPEG", "jpg"),
    ],
)
def test_allowed_mime_types_per_purpose(purpose, mime_type, extension) -> None:
    presigned = make_storage().presign_upload(
        purpose=purpose,
        filename="scan.whatever",
        mime_type=mime_type,
        owner_user_id=OWNER,
    )
    assert presigned.storage_key.startswith(f"{purpose.lower()}/{OWNER}/")
    assert presigned.storage_key.endswith(f".{extension}")
    assert presigned.headers == {"Content-Type": mime_type.lower()}


@pytest.mark.parametrize(
    "filename",
    [
        "../../etc/passwd.jpg",
        "..\\..\\windows\\id.png",
        "/absolute/path/photo.webp",
        "spaces and ünicode 📷.jpg",
        "no-extension",
        ".jpg",
        "archive.tar.gz",
        "tricky.jpg/../../escape.pdf",
    ],
)
def test_filename_cannot_escape_key_prefix(filename) -> None:
    key = new_storage_key(
        purpose="PROOF_PHOTO",
        owner_user_id=OWNER,
        filename=filename,
        mime_type="image/jpeg",
    )
    assert re.fullmatch(rf"proof_photo/{OWNER}/[0-9a-f-]{{36}}\.jpg", key)


def test_new_storage_key_without_mime_keeps_only_allowlisted_extension() -> None:
    assert new_storage_key(
        purpose="RIDER_DOCUMENT", owner_user_id=OWNER, filename="My Card.PDF"
    ).endswith(".pdf")
    assert new_storage_key(
        purpose="RIDER_DOCUMENT", owner_user_id=OWNER, filename="evil.html"
    ).endswith(".bin")


# --- TTL clamp ---------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (10, MIN_PRESIGN_TTL_SECONDS),
        (0, MIN_PRESIGN_TTL_SECONDS),
        (900, 900),
        (999999, MAX_PRESIGN_TTL_SECONDS),
        (None, 900),
    ],
)
def test_presign_ttl_is_clamped(given, expected) -> None:
    assert clamp_presign_ttl(given) == expected
    client = FakePresignClient()
    make_storage(client, presign_ttl_seconds=given).presign_download(
        storage_key="proof_photo/x/y.jpg"
    )
    assert client.calls[0][2] == expected


# --- failure wrapping / settings wiring ---------------------------------


def test_signing_failure_is_wrapped_without_leaking_detail() -> None:
    storage = make_storage(FakePresignClient(fail=True))
    with pytest.raises(StoragePresignFailed) as error:
        storage.presign_download(storage_key="proof_photo/x/y.jpg")
    assert error.value.status_code == 502
    assert SECRET not in str(error.value)


def test_settings_env_names_and_defaults(monkeypatch) -> None:
    from app.core.config import Settings

    defaults = Settings(_env_file=None)
    assert defaults.storage_provider == "none"
    assert defaults.storage_region == "auto"
    assert defaults.storage_presign_ttl_seconds == 900
    assert isinstance(get_storage_provider(defaults), UnconfiguredStorage)

    monkeypatch.setenv("STORAGE_PROVIDER", "s3")
    monkeypatch.setenv("STORAGE_BUCKET", "yenkopa-private-test")
    monkeypatch.setenv(
        "STORAGE_ENDPOINT_URL", "https://acct.r2.cloudflarestorage.com"
    )
    monkeypatch.setenv("STORAGE_ACCESS_KEY_ID", "fake-access-key-id")
    monkeypatch.setenv("STORAGE_SECRET_ACCESS_KEY", SECRET)
    monkeypatch.setenv("STORAGE_PRESIGN_TTL_SECONDS", "600")
    configured = Settings(_env_file=None)
    storage = get_storage_provider(configured, client=FakePresignClient())
    assert isinstance(storage, S3CompatibleStorage)


def test_real_boto3_presign_has_no_checksum_param() -> None:
    """Regression: boto3>=1.36 checksum defaults break R2 browser PUTs.

    Real boto3 client, fake credentials, offline signing only.
    """
    pytest.importorskip("boto3")
    storage = get_storage_provider(s3_settings())
    assert isinstance(storage, S3CompatibleStorage)
    config = storage._client.meta.config
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"
    presigned = storage.presign_upload(
        purpose="RIDER_DOCUMENT",
        filename="id.pdf",
        mime_type="application/pdf",
        owner_user_id=OWNER,
    )
    assert "checksum" not in presigned.upload_url.lower()


def test_upload_object_puts_bytes_and_returns_key() -> None:
    client = FakePresignClient()
    stored = make_storage(client).upload_object(
        purpose="RIDER_DOCUMENT", filename="NATIONAL ID.pdf",
        mime_type="application/pdf", owner_user_id=OWNER, body=b"%PDF-x")
    assert stored.storage_key.startswith(f"rider_document/{OWNER}/")
    assert stored.size_bytes == 6
    assert client.put_calls[0]["Bucket"] == "yenkopa-private-test"
    assert client.put_calls[0]["Body"] == b"%PDF-x"
    assert client.put_calls[0]["ContentType"] == "application/pdf"


def test_upload_object_rejected_is_named_without_secret() -> None:
    with pytest.raises(StorageUploadRejected) as caught:
        make_storage(FakePresignClient(fail=True)).upload_object(
            purpose="PROOF_PHOTO", filename="door.jpg",
            mime_type="image/jpeg", owner_user_id=OWNER, body=b"x")
    assert caught.value.code == "STORAGE_UPLOAD_REJECTED"
    assert SECRET not in str(caught.value)


def test_upload_object_validates_mime_size_and_empty() -> None:
    storage = make_storage()
    with pytest.raises(StorageError):
        storage.upload_object(purpose="PROOF_PHOTO", filename="x.pdf",
            mime_type="application/pdf", owner_user_id=OWNER, body=b"x")
    with pytest.raises(StorageUploadTooLarge):
        storage.upload_object(purpose="PROOF_PHOTO", filename="x.jpg",
            mime_type="image/jpeg", owner_user_id=OWNER,
            body=b"x" * (MAX_UPLOAD_BYTES + 1))
    with pytest.raises(StorageError):
        storage.upload_object(purpose="PROOF_PHOTO", filename="x.jpg",
            mime_type="image/jpeg", owner_user_id=OWNER, body=b"")


class _ProviderError(Exception):
    response = {"Error": {"Code": "AccessDenied",
                          "Message": "Access Denied"},
                "ResponseMetadata": {"HTTPStatusCode": 403}}


class _HealthClient(FakePresignClient):
    def __init__(self, *, fail_put=False):
        super().__init__()
        self.objects = {}
        self.fail_put = fail_put

    def put_object(self, **kwargs):
        if self.fail_put:
            raise _ProviderError()
        self.objects[kwargs["Key"]] = kwargs["Body"]
        return {}

    def get_object(self, **kwargs):
        import io
        return {"Body": io.BytesIO(self.objects[kwargs["Key"]])}

    def delete_object(self, **kwargs):
        self.objects.pop(kwargs["Key"], None)
        return {}


def test_health_check_write_read_delete() -> None:
    client = _HealthClient()
    health = make_storage(client).health_check()
    assert health.ok and health.wrote and health.read and health.deleted
    assert client.objects == {}


def test_health_check_returns_provider_code() -> None:
    with pytest.raises(StorageUploadRejected) as caught:
        make_storage(_HealthClient(fail_put=True)).health_check()
    assert caught.value.provider_code == "AccessDenied"
    assert caught.value.provider_status == 403


def test_upload_rejected_carries_provider_code(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        with pytest.raises(StorageUploadRejected) as caught:
            make_storage(_HealthClient(fail_put=True)).upload_object(
                purpose="RIDER_DOCUMENT", filename="id.pdf",
                mime_type="application/pdf", owner_user_id=OWNER, body=b"x")
    assert caught.value.provider_code == "AccessDenied"
    assert "provider_code=AccessDenied" in caplog.text
    assert SECRET not in caplog.text


def test_configure_logging_emits_provider_code(capsys) -> None:
    """Pre-existing root handler / LOG_LEVEL=ERROR must not swallow
    the storage provider_code line (Render logs showed nothing)."""
    import logging as _logging

    from app.core.logging import configure_logging
    root = _logging.getLogger()
    old_handlers, old_level = root.handlers[:], root.level
    app_logger = _logging.getLogger("app")
    old_app_level = app_logger.level
    try:
        root.handlers = [_logging.NullHandler()]  # host installed first
        configure_logging("ERROR")
        _logging.getLogger("app.modules.storage").warning(
            "Storage upload rejected provider_code=%s", "AccessDenied")
        assert "provider_code=AccessDenied" in capsys.readouterr().err
    finally:
        root.handlers, root.level = old_handlers, old_level
        app_logger.setLevel(old_app_level)
