from app.main import app


def test_merchant_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/merchants" in paths
    assert "/api/v1/merchants/me" in paths
    assert "/api/v1/merchants/me/branches" in paths
