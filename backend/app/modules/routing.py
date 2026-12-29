"""Road routing / ETA provider (decision D8, pilot-minimal OSRM).

The public OSRM demo server (router.project-osrm.org, FOSSGIS) is
restricted to reasonable, non-commercial use, at most 1 request per
second, with no uptime/latency/data guarantees, an identifying
User-Agent, and visible ODbL/OSRM attribution. YenkoPa is a commercial
pilot, so routing is FAIL-CLOSED by default (``ROUTING_PROVIDER=none``,
like storage/push/Bachs): nothing calls OSRM until Abdul explicitly
sets ``ROUTING_PROVIDER=osrm`` in the deployment environment, knowing
those terms. Pointing ``ROUTING_BASE_URL`` at a self-hosted OSRM (or a
commercial provider speaking the OSRM API) is the production path and
needs no code change.

When enabled, every failure mode — disabled, pacing budget exhausted,
timeout, HTTP error, ``NoRoute``, malformed payload, implausible
distance/duration — returns ``None`` and the caller falls back to the
straight-line estimate, labelled as such. A routed distance/duration
is never invented, and a fallback ETA is never presented as routed.

Guardrails for the public server: one shared provider instance per
process (cache + pacing survive across requests), an in-process TTL
cache keyed on ~11 m-rounded coordinates, and pacing that refuses
(falls back) instead of queueing when the 1 req/s budget is spent, so
bulk quotes and tracking polls cannot burst the demo server or stall
booking. Coordinates only are sent — no names, phones or addresses.
"""

import math
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import httpx

from app.modules.courier.pricing import (
    DistanceEstimate,
    HaversineRoadFactorProvider,
    straight_line_m,
)

OSRM_ATTRIBUTION = "Route © OpenStreetMap contributors, via OSRM"
SOURCE_OSRM_ROAD = "OSRM_ROAD"
SOURCE_STRAIGHT_LINE = "STRAIGHT_LINE_ESTIMATE"

# Public-demo policy ceiling. Self-hosted deployments may lower the
# interval via config; the default never exceeds 1 request/second.
DEFAULT_MIN_INTERVAL_SECONDS = 1.05
# Refuse (fall back) rather than wait longer than this for a pacing
# slot: a quote/tracking response must not stall behind other callers.
_MAX_PACING_WAIT_SECONDS = 0.25
_CACHE_MAX_ENTRIES = 512


@dataclass(frozen=True)
class RouteEstimate:
    distance_m: int
    duration_seconds: int
    source: str = SOURCE_OSRM_ROAD


class RouteProvider(Protocol):
    def route(
        self,
        *,
        from_latitude: float,
        from_longitude: float,
        to_latitude: float,
        to_longitude: float,
    ) -> RouteEstimate | None:
        """Road distance + duration, or None when unavailable (fail closed)."""


class OsrmRouteProvider:
    """OSRM ``/route/v1/driving`` client with cache, pacing, sanity bounds."""

    def __init__(
        self,
        *,
        base_url: str = "https://router.project-osrm.org",
        timeout_seconds: float = 2.5,
        cache_ttl_seconds: float = 300.0,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        user_agent: str = "YenkoPa/0.1 (+https://yenkopa.com)",
        transport: httpx.BaseTransport | None = None,
        clock=time.monotonic,
        sleeper=time.sleep,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._cache_ttl = cache_ttl_seconds
        self._min_interval = max(0.0, min_interval_seconds)
        self._user_agent = user_agent
        self._transport = transport
        self._clock = clock
        self._sleeper = sleeper
        self._lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, RouteEstimate]] = {}
        self._next_slot_at = 0.0

    @staticmethod
    def _cache_key(lat1: float, lng1: float, lat2: float, lng2: float) -> tuple:
        # ~11 m grid: rider GPS jitter reuses the cached route instead
        # of re-querying the public server on every tracking poll.
        return (round(lat1, 4), round(lng1, 4), round(lat2, 4), round(lng2, 4))

    def route(
        self,
        *,
        from_latitude: float,
        from_longitude: float,
        to_latitude: float,
        to_longitude: float,
    ) -> RouteEstimate | None:
        coords = (from_latitude, from_longitude, to_latitude, to_longitude)
        if not all(math.isfinite(c) for c in coords):
            return None
        if not (-90 <= from_latitude <= 90 and -90 <= to_latitude <= 90):
            return None
        if not (-180 <= from_longitude <= 180 and -180 <= to_longitude <= 180):
            return None
        straight = straight_line_m(
            from_latitude, from_longitude, to_latitude, to_longitude
        )
        if straight < 25:
            # Effectively already there; a routed call adds nothing.
            return None
        key = self._cache_key(*coords)
        now = self._clock()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and now - cached[0] < self._cache_ttl:
                return cached[1]
            wait = self._next_slot_at - now
            if wait > _MAX_PACING_WAIT_SECONDS:
                return None  # pacing budget spent: fall back, never burst
            self._next_slot_at = max(now, self._next_slot_at) + self._min_interval
        if wait > 0:
            self._sleeper(wait)
        estimate = self._fetch(coords, straight)
        if estimate is not None:
            with self._lock:
                if len(self._cache) >= _CACHE_MAX_ENTRIES:
                    self._cache.clear()
                self._cache[key] = (self._clock(), estimate)
        return estimate

    def _fetch(self, coords: tuple, straight: int) -> RouteEstimate | None:
        lat1, lng1, lat2, lng2 = coords
        # OSRM takes longitude,latitude order.
        url = (
            f"{self._base_url}/route/v1/driving/"
            f"{lng1:.6f},{lat1:.6f};{lng2:.6f},{lat2:.6f}"
        )
        try:
            with httpx.Client(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = client.get(
                    url,
                    params={
                        "overview": "false",
                        "alternatives": "false",
                        "steps": "false",
                    },
                    headers={"User-Agent": self._user_agent},
                )
            if response.status_code != 200:
                return None
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(payload, dict) or payload.get("code") != "Ok":
            return None
        routes = payload.get("routes")
        if not isinstance(routes, list) or not routes:
            return None
        first = routes[0]
        if not isinstance(first, dict):
            return None
        distance = first.get("distance")
        duration = first.get("duration")
        if not isinstance(distance, (int, float)) or isinstance(distance, bool):
            return None
        if not isinstance(duration, (int, float)) or isinstance(duration, bool):
            return None
        if not (math.isfinite(distance) and math.isfinite(duration)):
            return None
        distance_m = round(distance)
        duration_seconds = round(duration)
        # Sanity bounds: a snapped/wrong route must not price or ETA a
        # delivery. Road distance below ~70% of straight-line, or a
        # detour beyond 3.5x (+2 km slack), is treated as no route.
        if distance_m < 0.7 * straight:
            return None
        if distance_m > 3.5 * straight + 2000:
            return None
        if duration_seconds < 0:
            return None
        if distance_m >= 500 and duration_seconds == 0:
            return None
        # Implied average speed above 120 km/h is not an Accra rider.
        if duration_seconds > 0 and distance_m / duration_seconds > 33.4:
            return None
        return RouteEstimate(
            distance_m=distance_m, duration_seconds=duration_seconds
        )


class OsrmDistanceProvider:
    """Quote distance: OSRM road distance, else labelled straight-line.

    Implements the courier ``DistanceProvider`` interface. The fallback
    is the existing haversine x road-factor estimate with source
    ``HAVERSINE_ROAD_FACTOR`` and no duration — callers must label it
    a straight-line estimate and must not derive a routed ETA from it.
    """

    def __init__(
        self, route_provider: RouteProvider, *, road_factor: float
    ) -> None:
        self._routes = route_provider
        self._fallback = HaversineRoadFactorProvider(road_factor)

    def estimate(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        dropoff_latitude: float,
        dropoff_longitude: float,
    ) -> DistanceEstimate:
        routed = self._routes.route(
            from_latitude=pickup_latitude,
            from_longitude=pickup_longitude,
            to_latitude=dropoff_latitude,
            to_longitude=dropoff_longitude,
        )
        if routed is None:
            return self._fallback.estimate(
                pickup_latitude=pickup_latitude,
                pickup_longitude=pickup_longitude,
                dropoff_latitude=dropoff_latitude,
                dropoff_longitude=dropoff_longitude,
            )
        straight = straight_line_m(
            pickup_latitude, pickup_longitude, dropoff_latitude, dropoff_longitude
        )
        return DistanceEstimate(
            straight_line_m=straight,
            distance_m=routed.distance_m,
            road_factor=round(routed.distance_m / straight, 4) if straight else 1.0,
            source=SOURCE_OSRM_ROAD,
            duration_seconds=routed.duration_seconds,
        )


@lru_cache(maxsize=8)
def _shared_provider(
    base_url: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
    min_interval_seconds: float,
) -> OsrmRouteProvider:
    # One instance per config per process so the cache and the 1 req/s
    # pacing budget are shared by quotes, bulk quotes and tracking.
    return OsrmRouteProvider(
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
        min_interval_seconds=min_interval_seconds,
    )


def route_provider_from_settings(settings) -> RouteProvider | None:
    """Shared OSRM provider, or None when routing is disabled (default)."""
    if getattr(settings, "routing_provider", "none") != "osrm":
        return None
    return _shared_provider(
        settings.routing_base_url,
        float(settings.routing_timeout_seconds),
        float(settings.routing_cache_ttl_seconds),
        float(settings.routing_min_interval_seconds),
    )


def distance_provider_from_settings(settings, *, road_factor: float):
    """Quote distance provider for the endpoint layer.

    Disabled routing keeps today's exact behaviour (haversine x road
    factor); enabled routing prices on OSRM road distance with the
    labelled straight-line fallback.
    """
    provider = route_provider_from_settings(settings)
    if provider is None:
        return HaversineRoadFactorProvider(road_factor)
    return OsrmDistanceProvider(provider, road_factor=road_factor)
