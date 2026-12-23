from app.main import app


def test_rider_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/riders/me/apply" in paths
    assert "/api/v1/riders/me" in paths
    assert "/api/v1/riders/me/vehicles" in paths
    assert "/api/v1/riders/me/documents" in paths
