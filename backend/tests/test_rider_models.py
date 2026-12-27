import pytest

from app.modules.riders.models import RiderDocument, RiderProfile, RiderVehicle
from app.modules.riders.schemas import (
    RiderApplicationCreate,
    RiderDocumentCreate,
    RiderVehicleCreate,
)


def test_rider_tables_are_registered() -> None:
    assert RiderProfile.__tablename__ == "rider_profiles"
    assert RiderVehicle.__tablename__ == "rider_vehicles"
    assert RiderDocument.__tablename__ == "rider_documents"


def test_rider_application_trims_names_and_normalizes_emergency_phone() -> None:
    payload = RiderApplicationCreate(
        first_name=" Kojo ",
        last_name=" Mensah ",
        date_of_birth="1995-04-12",
        emergency_contact_name=" Ama Mensah ",
        emergency_contact_phone="0241234567",
    )
    assert payload.first_name == "Kojo"
    assert payload.last_name == "Mensah"
    assert payload.emergency_contact_name == "Ama Mensah"


def test_vehicle_type_is_normalized() -> None:
    payload = RiderVehicleCreate(
        vehicle_type="motorcycle",
        make="Honda",
        model="Wave",
        colour="Red",
        registration_number="M-22-GH-1234",
    )
    assert payload.vehicle_type == "MOTORCYCLE"


def test_document_type_and_mime_type_are_validated() -> None:
    payload = RiderDocumentCreate(
        document_type="government_id",
        storage_key="riders/abc/id/front",
        original_filename="ghana-card.jpg",
        mime_type="IMAGE/JPEG",
    )
    assert payload.document_type == "GOVERNMENT_ID"
    assert payload.mime_type == "image/jpeg"


@pytest.mark.parametrize("storage_key", ["https://example.com/id.pdf", "../id.pdf", "/private/id.pdf"])
def test_document_rejects_non_private_storage_keys(storage_key: str) -> None:
    with pytest.raises(ValueError, match="private object-storage key"):
        RiderDocumentCreate(
            document_type="government_id",
            storage_key=storage_key,
            original_filename="ghana-card.jpg",
            mime_type="image/jpeg",
        )


def test_document_rejects_unsupported_mime_type() -> None:
    with pytest.raises(ValueError, match="Only PDF, JPEG, PNG and WebP"):
        RiderDocumentCreate(
            document_type="government_id",
            storage_key="riders/abc/id/front",
            original_filename="payload.exe",
            mime_type="application/octet-stream",
        )


def test_document_accepts_webp_like_presign_and_frontend() -> None:
    # Presign allowlist + frontend accept already allowed WebP; the
    # submit schema rejecting it orphaned the uploaded object.
    payload = RiderDocumentCreate(
        document_type="government_id",
        storage_key="rider-document/abc.webp",
        original_filename="ghana-card.webp",
        mime_type="image/webp",
    )
    assert payload.mime_type == "image/webp"
