import type { LatLng } from "./pricing";

/**
 * Pilot zone (F-D7 recommended): Osu–Cantonments–Labadi–Airport Residential.
 * Approximate polygon for the F1 warning only — the backend has no geofence
 * yet, so outside-zone is a warning + waitlist prompt here, never a silent
 * rejection. F2/F6 must move the authoritative polygon server-side.
 * Vertices are [latitude, longitude], roughly clockwise from Airport.
 */
export const PILOT_ZONE_NAME = "Osu – Cantonments – Labadi – Airport Residential";
export const PILOT_POLYGON: ReadonlyArray<readonly [number, number]> = [
  [5.618, -0.202], // Airport / Dzorwulu edge
  [5.618, -0.158], // Airport City east
  [5.588, -0.138], // Labadi north-east
  [5.548, -0.132], // Labadi beach road
  [5.538, -0.172], // Osu south (coast)
  [5.556, -0.198], // Ridge / Osu west
  [5.588, -0.202], // Cantonments west
];

/** Ray-casting point-in-polygon; boundary counts as inside. */
export function isInPilotZone(point: LatLng): boolean {
  const { latitude: y, longitude: x } = point;
  let inside = false;
  for (let i = 0, j = PILOT_POLYGON.length - 1; i < PILOT_POLYGON.length; j = i++) {
    const [yi, xi] = PILOT_POLYGON[i];
    const [yj, xj] = PILOT_POLYGON[j];
    const crosses = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi;
    if (crosses) inside = !inside;
  }
  return inside;
}

export interface ZoneCheck { pickupInZone: boolean; dropoffInZone: boolean; bothInZone: boolean }
export function checkZone(pickup: LatLng, dropoff: LatLng): ZoneCheck {
  const pickupInZone = isInPilotZone(pickup);
  const dropoffInZone = isInPilotZone(dropoff);
  return { pickupInZone, dropoffInZone, bothInZone: pickupInZone && dropoffInZone };
}

/** Preset pilot-area pins so booking works before the F2 map pin-drop. */
export const PRESET_PLACES = [
  { area: "Osu", label: "Osu — Oxford Street", latitude: 5.556, longitude: -0.182 },
  { area: "Cantonments", label: "Cantonments", latitude: 5.586, longitude: -0.177 },
  { area: "Labadi", label: "Labadi", latitude: 5.564, longitude: -0.143 },
  { area: "Airport Residential", label: "Airport Residential", latitude: 5.603, longitude: -0.187 },
  { area: "Airport City", label: "Airport City", latitude: 5.605, longitude: -0.171 },
  { area: "Ridge", label: "Ridge", latitude: 5.570, longitude: -0.193 },
  { area: "Teshie", label: "Teshie", latitude: 5.588, longitude: -0.108 },
  { area: "Nungua", label: "Nungua", latitude: 5.603, longitude: -0.083 },
] as const;
