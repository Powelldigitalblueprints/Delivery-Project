/**
 * Pure geo helpers for F2 maps (no Leaflet import — this module is safe in
 * the initial bundle and in node-env unit tests). Distance/fee math itself
 * lives in lib/pricing (backend parity); this file is geometry + display
 * state for routes, ETAs and stale rider positions.
 */
import { haversineM, PRICING, type LatLng } from "./pricing";
import { PRESET_PLACES } from "./geofence";

export type { LatLng };

export const clamp01 = (n: number): number =>
  Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0;

/** Linear interpolation between two points (fine at pilot-zone scale). */
export function interpolate(a: LatLng, b: LatLng, fraction: number): LatLng {
  const t = clamp01(fraction);
  return {
    latitude: a.latitude + (b.latitude - a.latitude) * t,
    longitude: a.longitude + (b.longitude - a.longitude) * t,
  };
}

/**
 * A display route pickup -> dropoff with one gentle mid waypoint offset
 * perpendicular to the straight line, so the drawn line and the simulated
 * rider do not pretend Accra roads are straight. This is a visual aid only:
 * distance/fee always come from haversine x 1.3 (lib/pricing), never from
 * measuring this polyline. Deterministic (offset side fixed) for tests.
 */
export function displayRoute(a: LatLng, b: LatLng): LatLng[] {
  const mid = interpolate(a, b, 0.5);
  const dLat = b.latitude - a.latitude;
  const dLng = b.longitude - a.longitude;
  const len = Math.hypot(dLat, dLng);
  if (len === 0) return [a, b];
  const offset = Math.min(0.12 * len, 0.004); // ~ up to 440 m sideways
  const waypoint: LatLng = {
    latitude: mid.latitude + (-dLng / len) * offset,
    longitude: mid.longitude + (dLat / len) * offset,
  };
  return [a, interpolate(a, waypoint, 0.55), waypoint,
    interpolate(waypoint, b, 0.45), b];
}

/** Total straight-segment length of a polyline, metres. */
export function routeLengthM(route: readonly LatLng[]): number {
  let total = 0;
  for (let i = 1; i < route.length; i++) total += haversineM(route[i - 1], route[i]);
  return total;
}

/** Point at `fraction` of the polyline's arc length (0 = start, 1 = end). */
export function pointAlongRoute(route: readonly LatLng[], fraction: number): LatLng {
  if (route.length === 0) throw new Error("route must not be empty");
  if (route.length === 1) return route[0];
  const total = routeLengthM(route);
  if (total === 0) return route[0];
  let remaining = clamp01(fraction) * total;
  for (let i = 1; i < route.length; i++) {
    const seg = haversineM(route[i - 1], route[i]);
    if (remaining <= seg) return interpolate(route[i - 1], route[i], seg === 0 ? 0 : remaining / seg);
    remaining -= seg;
  }
  return route[route.length - 1];
}

/** Initial bearing a -> b in degrees clockwise from north (0-360). */
export function bearingDeg(a: LatLng, b: LatLng): number {
  const phi1 = (a.latitude * Math.PI) / 180;
  const phi2 = (b.latitude * Math.PI) / 180;
  const dLambda = ((b.longitude - a.longitude) * Math.PI) / 180;
  const y = Math.sin(dLambda) * Math.cos(phi2);
  const x = Math.cos(phi1) * Math.sin(phi2) -
    Math.sin(phi1) * Math.cos(phi2) * Math.cos(dLambda);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

/**
 * Honest ETA range from the backend's single eta_minutes estimate
 * (straight-line x 1.3 at 25 km/h). Never show a fake-precise minute:
 * widen by roughly -20% / +25% + 2 min, minimum width 3 min.
 */
export function etaRange(etaMinutes: number | null | undefined):
  { minMinutes: number; maxMinutes: number } | null {
  if (etaMinutes == null || !Number.isFinite(etaMinutes) || etaMinutes < 0) return null;
  const min = Math.max(1, Math.floor(etaMinutes * 0.8));
  const max = Math.max(min + 2, Math.ceil(etaMinutes * 1.25) + 2);
  return { minMinutes: min, maxMinutes: max };
}

/** ETA range computed locally from road distance (booking estimate). */
export function etaRangeForDistance(distanceM: number): { minMinutes: number; maxMinutes: number } {
  const ride = (distanceM / 1000 / PRICING.etaSpeedKmh) * 60;
  return etaRange(Math.max(1, ride))!;
}

/** UI stale threshold: task/F2 spec says >60 s. Backend is_stale uses 120 s
 *  (tracking_location_stale_seconds); the UI treats either as stale so a
 *  delayed dot is never presented as live. */
export const STALE_AFTER_SECONDS = 60;

export function isStaleAge(ageSeconds: number | null | undefined,
  thresholdSeconds = STALE_AFTER_SECONDS): boolean {
  return ageSeconds == null || !Number.isFinite(ageSeconds) || ageSeconds > thresholdSeconds;
}

/** Age of a position right now, from its recorded_at (falls back to the
 *  server-reported age at fetch time + elapsed since fetch). */
export function positionAgeSeconds(
  position: { recorded_at: string; age_seconds: number } | null | undefined,
  nowMs: number,
  fetchedAtMs?: number,
): number | null {
  if (!position) return null;
  const recorded = Date.parse(position.recorded_at);
  if (Number.isFinite(recorded)) return Math.max(0, Math.round((nowMs - recorded) / 1000));
  if (fetchedAtMs != null)
    return Math.max(0, position.age_seconds + Math.round((nowMs - fetchedAtMs) / 1000));
  return position.age_seconds;
}

export function formatAge(ageSeconds: number | null): string {
  if (ageSeconds == null) return "unknown";
  if (ageSeconds < 5) return "just now";
  if (ageSeconds < 60) return `${Math.round(ageSeconds)}s ago`;
  const m = Math.floor(ageSeconds / 60);
  return m === 1 ? "1 min ago" : `${m} min ago`;
}

const ARRIVING_STATUSES = new Set(["ARRIVING_PICKUP", "ARRIVING_DROPOFF"]);

/**
 * "Arriving" UI state: backend says so, or the rider is within 300 m
 * (straight line) of the target / ETA is 2 min or less while en route.
 */
export function isArriving(input: {
  status: string;
  etaMinutes?: number | null;
  rider?: LatLng | null;
  target?: LatLng | null;
}): boolean {
  if (ARRIVING_STATUSES.has(input.status)) return true;
  if (input.status !== "EN_ROUTE" && input.status !== "PICKED_UP") return false;
  if (input.rider && input.target)
    return haversineM(input.rider, input.target) <= 300;
  return input.etaMinutes != null && input.etaMinutes <= 2;
}

export const formatCoords = (p: LatLng): string =>
  `${p.latitude.toFixed(5)}, ${p.longitude.toFixed(5)}`;

export const formatDistanceKm = (distanceM: number): string =>
  distanceM < 1000 ? `${Math.round(distanceM)} m` : `${(distanceM / 1000).toFixed(1)} km`;


/** Rider GPS quality gate (2026-12-26 PD-EMGDF7: a wrong/IP fix put the
 * rider 208 km from pickup and silently blocked offers). Fixes worse
 * than this are not posted; the rider is told why and can set a manual
 * pin instead. Configurable per call for tests / future env wiring. */
export const MAX_FIX_ACCURACY_M = 1000;

/** Ghana bounding box (generous): lat 4.5–11.2, lng −3.3–1.3. A fix
 * outside it is a wrong-location browser/IP fix, never a real rider. */
export const GHANA_BOUNDS = {
  minLatitude: 4.5, maxLatitude: 11.2,
  minLongitude: -3.3, maxLongitude: 1.3,
} as const;

export function isInGhana(p: LatLng): boolean {
  return Number.isFinite(p.latitude) && Number.isFinite(p.longitude)
    && p.latitude >= GHANA_BOUNDS.minLatitude
    && p.latitude <= GHANA_BOUNDS.maxLatitude
    && p.longitude >= GHANA_BOUNDS.minLongitude
    && p.longitude <= GHANA_BOUNDS.maxLongitude;
}

export interface FixAssessment { ok: boolean; reason: string | null }

export function assessFix(
  fix: LatLng & { accuracyM?: number | null },
  maxAccuracyM: number = MAX_FIX_ACCURACY_M,
): FixAssessment {
  if (!isInGhana(fix))
    return { ok: false, reason:
      "GPS fix is outside Ghana — your browser is reporting a wrong " +
      "location. It was not sent. Allow precise location, or set your " +
      "pin manually below." };
  if (fix.accuracyM != null && fix.accuracyM > maxAccuracyM)
    return { ok: false, reason:
      `GPS accuracy is ±${Math.round(fix.accuracyM)} m (needs ` +
      `≤${maxAccuracyM} m) — fix not sent, it would put you in the ` +
      "wrong place for offers. Move outdoors / allow precise location, " +
      "or set your pin manually below." };
  return { ok: true, reason: null };
}

/** Coarse area label: nearest preset place, with distance. Display only. */
export function nearestPresetArea(p: LatLng):
  { area: string; distanceM: number } {
  let best: (typeof PRESET_PLACES)[number] = PRESET_PLACES[0];
  let bestM = Infinity;
  for (const place of PRESET_PLACES) {
    const d = haversineM(p, place);
    if (d < bestM) { bestM = d; best = place; }
  }
  return { area: best.area, distanceM: Math.round(bestM) };
}

/** Honest source labels for distance/ETA (D8 routing). A routed value
 *  and a straight-line estimate must never read the same. */
export const OSRM_ATTRIBUTION = "Route © OpenStreetMap contributors, via OSRM";

export function distanceSourceLabel(source: string | null | undefined): string {
  if (source === "OSRM_ROAD") return "road route";
  if (source === "HAVERSINE_ROAD_FACTOR") return "straight-line estimate";
  return "estimate";
}

export function etaSourceLabel(source: string | null | undefined): string {
  if (source === "OSRM_ROAD") return "road-route ETA";
  if (source === "STRAIGHT_LINE_ESTIMATE") return "straight-line ETA estimate";
  return "ETA estimate";
}

export const isRoutedSource = (source: string | null | undefined): boolean =>
  source === "OSRM_ROAD";
