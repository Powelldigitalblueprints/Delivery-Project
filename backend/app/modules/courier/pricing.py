"""Courier pricing and distance estimation (design §5, decisions D1-D3).

All money is integer pesewas. Pricing values come from settings (config,
not constants) and every quote snapshots the exact config it used, so a
later config change never reprices an existing quote or order.

Distance: decision D8 routing is pilot-minimal OSRM behind this same
interface (app.modules.routing), fail-closed and disabled by default.
The default provider estimates road distance as straight-line
(haversine) distance times a configurable road factor, and remains
the labelled fallback whenever routing is off or unavailable.
"""

import math
from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from app.core.config import Settings


@dataclass(frozen=True)
class PricingConfig:
    version: str
    base_fare_pesewas: int
    per_km_pesewas: int
    minimum_fare_pesewas: int
    cancel_fee_en_route_pesewas: int
    wait_free_minutes: int
    wait_per_minute_pesewas: int
    wait_cap_pesewas: int
    rider_share_percent: int
    rider_minimum_pesewas: int
    road_factor: float
    quote_ttl_seconds: int
    # decision D6 (settled 2026-12-23): no surge at launch; multiplier config at 1.0,
    # capped at surge_max_multiplier if ever enabled on evidence.
    surge_enabled: bool = False
    surge_multiplier: float = 1.0
    surge_max_multiplier: float = 1.25

    @classmethod
    def from_settings(cls, settings: Settings) -> "PricingConfig":
        return cls(
            version=settings.courier_pricing_version,
            base_fare_pesewas=settings.courier_base_fare_pesewas,
            per_km_pesewas=settings.courier_per_km_pesewas,
            minimum_fare_pesewas=settings.courier_minimum_fare_pesewas,
            cancel_fee_en_route_pesewas=settings.courier_cancel_fee_en_route_pesewas,
            wait_free_minutes=settings.courier_wait_free_minutes,
            wait_per_minute_pesewas=settings.courier_wait_per_minute_pesewas,
            wait_cap_pesewas=settings.courier_wait_cap_pesewas,
            rider_share_percent=settings.courier_rider_share_percent,
            rider_minimum_pesewas=settings.courier_rider_minimum_pesewas,
            road_factor=settings.courier_road_factor,
            quote_ttl_seconds=settings.courier_quote_ttl_seconds,
            surge_enabled=settings.surge_enabled,
            surge_multiplier=settings.surge_multiplier,
            surge_max_multiplier=settings.surge_max_multiplier,
        )

    def snapshot(self) -> dict:
        """JSON-safe copy stored on the quote (design §1 quote snapshot)."""
        return asdict(self)


def _round_pesewas(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def compute_delivery_fee_pesewas(distance_m: int, config: PricingConfig) -> int:
    """Distance fare: base + per-km, floored at the minimum fare (D1)."""
    if distance_m < 0:
        raise ValueError("distance_m cannot be negative")
    distance_charge = Decimal(config.per_km_pesewas) * Decimal(distance_m) / Decimal(1000)
    fare = Decimal(config.base_fare_pesewas) + distance_charge
    if config.surge_enabled:
        multiplier = min(
            Decimal(str(config.surge_multiplier)),
            Decimal(str(config.surge_max_multiplier)),
        )
        if multiplier > 1:
            fare *= multiplier
    return max(config.minimum_fare_pesewas, _round_pesewas(fare))


def compute_rider_earnings_pesewas(delivery_fee_pesewas: int, config: PricingConfig) -> int:
    """Rider share of the fee with a per-delivery minimum (D3)."""
    share = _round_pesewas(
        Decimal(delivery_fee_pesewas) * Decimal(config.rider_share_percent) / Decimal(100)
    )
    return max(config.rider_minimum_pesewas, share)


def compute_return_fare_pesewas(
    original_fee_pesewas: int, return_distance_m: int, config: PricingConfig
) -> int:
    """Return trip priced by the same formula, capped at the original (D2)."""
    return min(
        original_fee_pesewas,
        compute_delivery_fee_pesewas(return_distance_m, config),
    )


def compute_wait_fee_pesewas(minutes_waited: int, config: PricingConfig) -> int:
    """Free wait window, then per-minute up to the cap (D2)."""
    billable = max(0, minutes_waited - config.wait_free_minutes)
    return min(config.wait_cap_pesewas, billable * config.wait_per_minute_pesewas)


@dataclass(frozen=True)
class DistanceEstimate:
    straight_line_m: int
    distance_m: int  # distance the fare is priced on
    road_factor: float
    source: str  # OSRM_ROAD | HAVERSINE_ROAD_FACTOR
    # Routed duration only. None on the straight-line fallback: no ETA
    # is ever derived from an unrouted estimate at quote time.
    duration_seconds: int | None = None


def straight_line_m(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> int:
    """Haversine straight-line distance in metres."""
    earth_radius_m = 6_371_000
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return round(2 * earth_radius_m * math.asin(min(1.0, math.sqrt(haversine))))


class DistanceProvider(Protocol):
    def estimate(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        dropoff_latitude: float,
        dropoff_longitude: float,
    ) -> DistanceEstimate:
        """Estimate the priced distance between two coordinate pairs."""


class HaversineRoadFactorProvider:
    """Straight-line distance x road factor (labelled fallback)."""

    def __init__(self, road_factor: float) -> None:
        if road_factor < 1:
            raise ValueError("road_factor must be at least 1")
        self.road_factor = road_factor

    def estimate(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        dropoff_latitude: float,
        dropoff_longitude: float,
    ) -> DistanceEstimate:
        straight = straight_line_m(
            pickup_latitude, pickup_longitude, dropoff_latitude, dropoff_longitude
        )
        return DistanceEstimate(
            straight_line_m=straight,
            distance_m=round(straight * self.road_factor),
            road_factor=self.road_factor,
            source="HAVERSINE_ROAD_FACTOR",
        )
