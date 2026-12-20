from app.main import app


def test_customer_profile_and_address_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/customers/me" in paths
    assert "/api/v1/customers/me/addresses" in paths
    assert "/api/v1/customers/me/addresses/{address_id}" in paths
