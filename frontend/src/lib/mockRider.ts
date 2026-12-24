/**
 * Simulated rider for SAMPLE/mock mode only (F2). Pure and deterministic:
 * given elapsed time it returns where the sample rider is on the display
 * route pickup -> dropoff, the delivery status, and an ETA estimate using
 * the same speed assumption as the backend (25 km/h, haversine x 1.3).
 * Never used in live mode; the UI labels it SAMPLE wherever it appears.
 */
import { displayRoute, pointAlongRoute, clamp01 } from "./geo";
import { haversineM, PRICING, roadDistanceM, type LatLng } from "./pricing";

export interface MockRiderState {
  position: LatLng;
  /** 0 at pickup, 1 at dropoff. */
  fraction: number;
  status: "EN_ROUTE" | "ARRIVING_DROPOFF" | "DELIVERED";
  etaMinutes: number | null;
  isTerminal: boolean;
}

export interface MockRiderOptions {
  pickup: LatLng;
  dropoff: LatLng;
  /** Full trip duration; default 4 minutes so a demo visibly moves. */
  durationMs?: number;
  /** Hold at DELIVERED this long, then loop (demo only). Default 30 s. */
  deliveredHoldMs?: number;
}

export const MOCK_TRIP_DURATION_MS = 240_000;
export const MOCK_DELIVERED_HOLD_MS = 30_000;

/** Ease-in-out so the sample rider accelerates/decelerates like a human. */
export const easeInOut = (t: number): number => {
  const x = clamp01(t);
  return x * x * (3 - 2 * x);
};

export function mockRiderAt(elapsedMs: number, options: MockRiderOptions): MockRiderState {
  const duration = options.durationMs ?? MOCK_TRIP_DURATION_MS;
  const hold = options.deliveredHoldMs ?? MOCK_DELIVERED_HOLD_MS;
  const cycle = duration + hold;
  const t = cycle > 0 ? ((elapsedMs % cycle) + cycle) % cycle : 0;

  if (t >= duration) {
    return { position: options.dropoff, fraction: 1, status: "DELIVERED",
      etaMinutes: null, isTerminal: true };
  }
  const fraction = easeInOut(t / duration);
  const route = displayRoute(options.pickup, options.dropoff);
  const position = pointAlongRoute(route, fraction);
  const remainingRoadM = roadDistanceM(position, options.dropoff).distanceM;
  const etaMinutes = Math.max(1,
    Math.ceil((remainingRoadM / 1000 / PRICING.etaSpeedKmh) * 60));
  const nearDropoff = haversineM(position, options.dropoff) <= 300;
  return {
    position, fraction,
    status: fraction >= 0.85 || nearDropoff ? "ARRIVING_DROPOFF" : "EN_ROUTE",
    etaMinutes, isTerminal: false,
  };
}
