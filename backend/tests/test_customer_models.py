from app.modules.customers.models import Address, CustomerProfile
from app.modules.customers.schemas import AddressCreate, AddressUpdate


def test_customer_tables_are_registered() -> None:
    assert CustomerProfile.__tablename__ == "customer_profiles"
    assert Address.__tablename__ == "addresses"


def test_address_has_one_default_per_user_partial_index() -> None:
    indexes = {index.name: index for index in Address.__table__.indexes}
    index = indexes["uq_addresses_one_default_per_user"]
    assert index.unique is True
    assert "is_default IS TRUE" in str(index.dialect_options["postgresql"]["where"])


def test_address_coordinates_must_be_paired() -> None:
    try:
        AddressCreate(
            label="Home",
            recipient_name="Ama",
            recipient_phone="0241234567",
            address_line_1="House 4",
            area="East Legon",
            city="Accra",
            region="Greater Accra",
            latitude=5.6,
        )
    except ValueError as exc:
        assert "supplied together" in str(exc)
    else:
        raise AssertionError("A single coordinate must be rejected")


def test_address_update_cannot_change_only_one_coordinate() -> None:
    try:
        AddressUpdate(latitude=5.6)
    except ValueError as exc:
        assert "updated together" in str(exc)
    else:
        raise AssertionError("A partial coordinate update must be rejected")


def test_address_country_code_is_normalized() -> None:
    payload = AddressCreate(
        label="Home",
        recipient_name="Ama",
        recipient_phone="0241234567",
        address_line_1="House 4",
        area="East Legon",
        city="Accra",
        region="Greater Accra",
        country_code="gh",
    )
    assert payload.country_code == "GH"


def test_address_rejects_whitespace_only_required_fields() -> None:
    try:
        AddressCreate(
            label="   ",
            recipient_name="Ama",
            recipient_phone="0241234567",
            address_line_1="House 4",
            area="East Legon",
            city="Accra",
            region="Greater Accra",
        )
    except ValueError as exc:
        assert "blank" in str(exc)
    else:
        raise AssertionError("Whitespace-only required text must be rejected")


def test_address_update_rejects_null_recipient_phone() -> None:
    try:
        AddressUpdate(recipient_phone=None)
    except ValueError as exc:
        assert "cannot be null" in str(exc)
    else:
        raise AssertionError("Recipient phone cannot be cleared with null")
