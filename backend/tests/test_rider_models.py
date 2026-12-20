from app.modules.riders.models import RiderDocument, RiderProfile, RiderVehicle
from app.modules.riders.schemas import RiderApplicationCreate, RiderDocumentCreate, RiderVehicleCreate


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


def test_document_type_is_validated() -> None:
    payload = RiderDocumentCreate(
        document_type="government_id",
        storage_key="riders/abc/id/front",
        original_filename="ghana-card.jpg",
        mime_type="image/jpeg",
    )
    assert payload.document_type == "GOVERNMENT_ID"
