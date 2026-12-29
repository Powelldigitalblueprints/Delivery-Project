"""Routing/ETA (D8): OSRM provider, labelled fallback, config gates.

No network: httpx MockTransport only. Routing is fail-closed and off
by default, so these tests also pin that default.
"""

from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.courier.pricing import HaversineRoadFactorProvider
from app.modules.courier.service import quote_eta
from app.modules.routing import (
    OsrmDistanceProvider,
    OsrmRouteProvider,
    RouteEstimate,
    distance_provider_from_settings,
    route_provider_from_settings,
)
from app.modules.tracking.schemas import TrackingPosition
from app.modules.tracking.service import TrackingConfig, _eta

OSU = (5.556, -0.182)
LABADI = (5.564, -0.143)


def _provider(handler, **overrides) -> OsrmRouteProvider:
    kwargs = {
        "transport": httpx.MockTransport(handler),
        "min_interval_seconds": 0.0,
    }
    kwargs.update(overrides)
    return OsrmRouteProvider(**kwargs)


def _ok_handler(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "routes": [{"distance": 5200.4, "duration": 780.2}],
            },
        )

    return handler


def _route(provider: OsrmRouteProvider):
    return provider.route(
        from_latitude=OSU[0],
        from_longitude=OSU[1],
        to_latitude=LABADI[0],
        to_longitude=LABADI[1],
    )


def test_osrm_success_parses_distance_duration_and_lng_lat_order() -> None:
    calls: list = []
    estimate = _route(_provider(_ok_handler(calls)))
    assert estimate == RouteEstimate(distance_m=5200, duration_seconds=780)
    url = str(calls[0].url)
    # OSRM order is longitude,latitude.
    assert "/route/v1/driving/-0.182000,5.556000;-0.143000,5.564000" in url
    assert "overview=false" in url
    assert calls[0].headers["user-agent"].startswith("YenkoPa/")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"code": "Error"}),
        httpx.Response(200, json={"code": "NoRoute", "routes": []}),
        httpx.Response(200, json={"code": "Ok", "routes": []}),
        httpx.Response(200, json={"code": "Ok", "routes": [{"distance": "x"}]}),
        httpx.Response(200, text="not json"),
        # Implausible: far below straight-line, and absurd detour.
        httpx.Response(
            200, json={"code": "Ok", "routes": [{"distance": 100, "duration": 60}]}
        ),
        httpx.Response(
            200,
            json={"code": "Ok", "routes": [{"distance": 90000, "duration": 3600}]},
        ),
        # Implausible speed for an Accra rider.
        httpx.Response(
            200, json={"code": "Ok", "routes": [{"distance": 5200, "duration": 60}]}
        ),
    ],
)
def test_osrm_failures_return_none(response: httpx.Response) -> None:
    provider = _provider(lambda request: response)
    assert _route(provider) is None


def test_osrm_timeout_returns_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    assert _route(_provider(handler)) is None


def test_osrm_cache_reuses_route_without_second_call() -> None:
    calls: list = []
    provider = _provider(_ok_handler(calls))
    assert _route(provider) is not None
    assert _route(provider) is not None
    assert len(calls) == 1


def test_osrm_pacing_falls_back_instead_of_bursting() -> None:
    calls: list = []
    now = [1000.0]
    provider = _provider(
        _ok_handler(calls),
        min_interval_seconds=1.05,
        clock=lambda: now[0],
        sleeper=lambda seconds: None,
    )
    assert _route(provider) is not None
    # Distinct coordinates inside the 1s budget: refuse, do not call.
    refused = provider.route(
        from_latitude=5.586,
        from_longitude=-0.177,
        to_latitude=LABADI[0],
        to_longitude=LABADI[1],
    )
    assert refused is None
    assert len(calls) == 1
    now[0] += 2.0
    assert (
        provider.route(
            from_latitude=5.586,
            from_longitude=-0.177,
            to_latitude=LABADI[0],
            to_longitude=LABADI[1],
        )
        is not None
    )
    assert len(calls) == 2


def test_distance_provider_routed_and_labelled_fallback() -> None:
    calls: list = []
    routed = OsrmDistanceProvider(
        _provider(_ok_handler(calls)), road_factor=1.3
    ).estimate(
        pickup_latitude=OSU[0],
        pickup_longitude=OSU[1],
        dropoff_latitude=LABADI[0],
        dropoff_longitude=LABADI[1],
    )
    assert routed.source == "OSRM_ROAD"
    assert routed.distance_m == 5200
    assert routed.duration_seconds == 780

    fallback = OsrmDistanceProvider(
        _provider(lambda request: httpx.Response(503, json={})),
        road_factor=1.3,
    ).estimate(
        pickup_latitude=OSU[0],
        pickup_longitude=OSU[1],
        dropoff_latitude=LABADI[0],
        dropoff_longitude=LABADI[1],
    )
    expected = HaversineRoadFactorProvider(1.3).estimate(
        pickup_latitude=OSU[0],
        pickup_longitude=OSU[1],
        dropoff_latitude=LABADI[0],
        dropoff_longitude=LABADI[1],
    )
    assert fallback == expected
    assert fallback.source == "HAVERSINE_ROAD_FACTOR"
    assert fallback.duration_seconds is None


def test_routing_disabled_by_default_fail_closed() -> None:
    settings = Settings()
    assert settings.routing_provider == "none"
    assert route_provider_from_settings(settings) is None
    provider = distance_provider_from_settings(settings, road_factor=1.3)
    assert isinstance(provider, HaversineRoadFactorProvider)


def test_routing_config_validation() -> None:
    assert Settings(routing_provider="OSRM").routing_provider == "osrm"
    with pytest.raises(ValidationError):
        Settings(routing_provider="google")
    with pytest.raises(ValidationError):
        Settings(routing_base_url="http://router.project-osrm.org")
    assert (
        Settings(routing_base_url="http://localhost:5000/").routing_base_url
        == "http://localhost:5000"
    )
    with pytest.raises(ValidationError):
        Settings(routing_timeout_seconds=60)


def test_quote_eta_only_from_routed_duration() -> None:
    routed = SimpleNamespace(
        pricing_snapshot={
            "routing": {"source": "OSRM_ROAD", "duration_seconds": 780}
        }
    )
    assert quote_eta(routed) == (13, "OSRM_ROAD")
    fallback = SimpleNamespace(
        pricing_snapshot={
            "routing": {"source": "HAVERSINE_ROAD_FACTOR", "duration_seconds": None}
        }
    )
    assert quote_eta(fallback) == (None, None)
    legacy = SimpleNamespace(pricing_snapshot={"version": "aggressive-v1"})
    assert quote_eta(legacy) == (None, None)


def _tracking_ctx():
    return SimpleNamespace(
        task=SimpleNamespace(status="EN_ROUTE"),
        quote=SimpleNamespace(
            pickup_latitude=OSU[0],
            pickup_longitude=OSU[1],
            dropoff_latitude=LABADI[0],
            dropoff_longitude=LABADI[1],
        ),
    )


def _position() -> TrackingPosition:
    from datetime import UTC, datetime

    return TrackingPosition(
        latitude=OSU[0],
        longitude=OSU[1],
        accuracy_m=10,
        recorded_at=datetime.now(UTC),
        age_seconds=5,
        is_stale=False,
    )


class _FakeRoutes:
    def __init__(self, result):
        self.result = result

    def route(self, **kwargs):
        return self.result


def test_tracking_eta_routed_labelled_and_fallback_labelled() -> None:
    routed_config = TrackingConfig(
        route_provider=_FakeRoutes(RouteEstimate(5200, 780))
    )
    assert _eta(_tracking_ctx(), _position(), routed_config) == (
        13,
        "DROPOFF",
        "OSRM_ROAD",
        5200,
    )
    fallback_config = TrackingConfig(route_provider=_FakeRoutes(None))
    minutes, target, source, distance = _eta(
        _tracking_ctx(), _position(), fallback_config
    )
    assert target == "DROPOFF"
    assert source == "STRAIGHT_LINE_ESTIMATE"
    assert minutes is not None and minutes >= 1
    assert distance is not None and distance > 0
    # Disabled routing (default config) is the same labelled fallback.
    assert _eta(_tracking_ctx(), _position(), TrackingConfig())[2] == (
        "STRAIGHT_LINE_ESTIMATE"
    )
    # Stale position: no ETA from any source.
    stale = _position().model_copy(update={"is_stale": True})
    assert _eta(_tracking_ctx(), stale, routed_config) == (
        None,
        "DROPOFF",
        None,
        None,
    )
