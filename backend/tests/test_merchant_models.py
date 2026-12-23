from app.modules.merchants.models import Merchant, MerchantBranch
from app.modules.merchants.schemas import BranchCreate, MerchantCreate


def test_merchant_tables_are_registered() -> None:
    assert Merchant.__tablename__ == "merchants"
    assert MerchantBranch.__tablename__ == "merchant_branches"


def test_merchant_status_constraint_exists() -> None:
    names = {constraint.name for constraint in Merchant.__table__.constraints}
    assert "ck_merchants_status" in names


def test_branch_coordinates_must_be_paired() -> None:
    try:
        BranchCreate(name="Osu", address_line_1="Oxford Street", area="Osu", city="Accra", latitude=5.55)
    except ValueError as exc:
        assert "supplied together" in str(exc)
    else:
        raise AssertionError("A single coordinate must be rejected")


def test_merchant_create_trims_and_validates_text() -> None:
    payload = MerchantCreate(
        legal_name=" Collins Foods Ltd ",
        display_name=" Collins Foods ",
        business_type=" Restaurant ",
        contact_phone="0241234567",
        branch_name=" Main ",
        address_line_1=" House 2 ",
        area=" Osu ",
        city=" Accra ",
    )
    assert payload.legal_name == "Collins Foods Ltd"
    assert payload.display_name == "Collins Foods"
    assert payload.area == "Osu"
