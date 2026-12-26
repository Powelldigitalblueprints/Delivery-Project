import { describe, expect, it } from "vitest";
import {
  assessFix, bearingDeg, displayRoute, etaRange, etaRangeForDistance,
  formatAge, isInGhana, nearestPresetArea,
  interpolate, isArriving, isStaleAge, pointAlongRoute, positionAgeSeconds,
  routeLengthM,
} from "../lib/geo";
import { isInPilotZone, PILOT_POLYGON } from "../lib/geofence";
import { haversineM, roadDistanceM, deliveryFeePesewas } from "../lib/pricing";

const OSU = { latitude: 5.556, longitude: -0.182 };
const LABADI = { latitude: 5.564, longitude: -0.143 };
const CANTONMENTS = { latitude: 5.586, longitude: -0.177 };
const AIRPORT_RES = { latitude: 5.603, longitude: -0.187 };

describe("geo math (F2)", () => {
  it("interpolates endpoints and midpoint, clamping fraction", () => {
    expect(interpolate(OSU, LABADI, 0)).toEqual(OSU);
    expect(interpolate(OSU, LABADI, 1)).toEqual(LABADI);
    const mid = interpolate(OSU, LABADI, 0.5);
    expect(mid.latitude).toBeCloseTo(5.56, 6);
    expect(mid.longitude).toBeCloseTo(-0.1625, 6);
    expect(interpolate(OSU, LABADI, 2)).toEqual(LABADI);
    expect(interpolate(OSU, LABADI, -1)).toEqual(OSU);
  });

  it("display route starts/ends at the pins and is longer than straight line", () => {
    const route = displayRoute(OSU, LABADI);
    expect(route[0]).toEqual(OSU);
    expect(route[route.length - 1]).toEqual(LABADI);
    expect(routeLengthM(route)).toBeGreaterThan(haversineM(OSU, LABADI));
    // Same-point route does not blow up.
    expect(displayRoute(OSU, OSU)).toEqual([OSU, OSU]);
  });

  it("pointAlongRoute follows arc length: 0, 0.5, 1 and monotonic progress", () => {
    const route = displayRoute(OSU, LABADI);
    expect(pointAlongRoute(route, 0)).toEqual(OSU);
    expect(pointAlongRoute(route, 1)).toEqual(LABADI);
    const quarter = pointAlongRoute(route, 0.25);
    const half = pointAlongRoute(route, 0.5);
    const threeQuarter = pointAlongRoute(route, 0.75);
    expect(haversineM(OSU, quarter)).toBeLessThan(haversineM(OSU, half));
    expect(haversineM(OSU, half)).toBeLessThan(haversineM(OSU, threeQuarter));
    expect(() => pointAlongRoute([], 0.5)).toThrow();
  });

  it("bearing: Osu -> Labadi heads roughly east, reverse roughly west", () => {
    expect(bearingDeg(OSU, LABADI)).toBeGreaterThan(60);
    expect(bearingDeg(OSU, LABADI)).toBeLessThan(110);
    expect(bearingDeg(LABADI, OSU)).toBeGreaterThan(240);
    expect(bearingDeg(LABADI, OSU)).toBeLessThan(290);
  });

  it("quote display math stays backend-consistent (haversine x 1.3, GH₵10+2/km, min GH₵16)", () => {
    const { straightLineM, distanceM } = roadDistanceM(OSU, LABADI);
    expect(distanceM).toBe(Math.round(straightLineM * 1.3));
    // ~4.4 km straight -> ~5.7 km road -> 1000 + 2*5.7*100 ≈ GH₵21.4
    expect(deliveryFeePesewas(distanceM)).toBeGreaterThan(2000);
    expect(deliveryFeePesewas(distanceM)).toBeLessThan(2300);
    expect(deliveryFeePesewas(roadDistanceM(OSU, OSU).distanceM)).toBe(1600);
  });
});

describe("pilot geofence polygon (F2 visual = F1 polygon)", () => {
  it("contains pilot areas, excludes Tema/Madina/sea south of Osu", () => {
    for (const p of [OSU, LABADI, CANTONMENTS, AIRPORT_RES])
      expect(isInPilotZone(p)).toBe(true);
    expect(isInPilotZone({ latitude: 5.669, longitude: 0.017 })).toBe(false); // Tema
    expect(isInPilotZone({ latitude: 5.683, longitude: -0.167 })).toBe(false); // Madina
    expect(isInPilotZone({ latitude: 5.52, longitude: -0.18 })).toBe(false); // Gulf of Guinea
    expect(isInPilotZone({ latitude: 5.60, longitude: -0.25 })).toBe(false); // west of zone
  });

  it("polygon is a sane closed-ish ring around the pilot areas", () => {
    expect(PILOT_POLYGON.length).toBeGreaterThanOrEqual(6);
    const lats = PILOT_POLYGON.map(([lat]) => lat);
    const lngs = PILOT_POLYGON.map(([, lng]) => lng);
    expect(Math.min(...lats)).toBeLessThan(OSU.latitude);
    expect(Math.max(...lats)).toBeGreaterThan(AIRPORT_RES.latitude);
    expect(Math.min(...lngs)).toBeLessThan(OSU.longitude);
    expect(Math.max(...lngs)).toBeGreaterThan(LABADI.longitude);
  });
});

describe("ETA range + stale + arriving state (F2 tracking)", () => {
  it("etaRange widens a single estimate, never fake-precise", () => {
    expect(etaRange(null)).toBeNull();
    expect(etaRange(undefined)).toBeNull();
    expect(etaRange(10)).toEqual({ minMinutes: 8, maxMinutes: 15 });
    const small = etaRange(1)!;
    expect(small.minMinutes).toBe(1);
    expect(small.maxMinutes).toBeGreaterThanOrEqual(small.minMinutes + 2);
    expect(etaRangeForDistance(5700).maxMinutes)
      .toBeGreaterThan(etaRangeForDistance(5700).minMinutes);
  });

  it("stale after 60s (UI threshold), unknown age counts as stale", () => {
    expect(isStaleAge(0)).toBe(false);
    expect(isStaleAge(60)).toBe(false);
    expect(isStaleAge(61)).toBe(true);
    expect(isStaleAge(121)).toBe(true); // backend is_stale threshold too
    expect(isStaleAge(null)).toBe(true);
    expect(isStaleAge(undefined)).toBe(true);
  });

  it("positionAgeSeconds ticks from recorded_at, falls back to server age", () => {
    const now = Date.parse("2026-12-24T04:00:00Z");
    expect(positionAgeSeconds(
      { recorded_at: "2026-12-24T03:59:30Z", age_seconds: 5 }, now)).toBe(30);
    expect(positionAgeSeconds(
      { recorded_at: "not-a-date", age_seconds: 40 }, now, now - 15000)).toBe(55);
    expect(positionAgeSeconds(null, now)).toBeNull();
    expect(formatAge(2)).toBe("just now");
    expect(formatAge(45)).toBe("45s ago");
    expect(formatAge(180)).toBe("3 min ago");
  });

  it("arriving: backend status, proximity, or ETA<=2 while en route", () => {
    expect(isArriving({ status: "ARRIVING_DROPOFF" })).toBe(true);
    expect(isArriving({ status: "ARRIVING_PICKUP" })).toBe(true);
    expect(isArriving({ status: "EN_ROUTE", rider: LABADI, target: LABADI })).toBe(true);
    expect(isArriving({ status: "EN_ROUTE", rider: OSU, target: LABADI })).toBe(false);
    expect(isArriving({ status: "EN_ROUTE", etaMinutes: 2 })).toBe(true);
    expect(isArriving({ status: "EN_ROUTE", etaMinutes: 9 })).toBe(false);
    expect(isArriving({ status: "SEARCHING", etaMinutes: 1 })).toBe(false);
    expect(isArriving({ status: "DELIVERED", etaMinutes: 0 })).toBe(false);
  });
});


describe("rider GPS quality gate (PD-EMGDF7)", () => {
  const TESHIE = { latitude: 5.588, longitude: -0.108 };
  it("accepts a precise Ghana fix", () => {
    expect(assessFix({ ...TESHIE, accuracyM: 25 }).ok).toBe(true);
    expect(assessFix({ ...TESHIE, accuracyM: null }).ok).toBe(true);
    expect(isInGhana(TESHIE)).toBe(true);
  });
  it("rejects accuracy worse than 1000 m with a reason", () => {
    const v = assessFix({ ...TESHIE, accuracyM: 5000 });
    expect(v.ok).toBe(false);
    expect(v.reason).toContain("±5000 m");
    expect(assessFix({ ...TESHIE, accuracyM: 500 }, 100).ok).toBe(false);
  });
  it("rejects outside-Ghana (wrong/IP) fixes", () => {
    // ~208 km north of Teshie is still Ghana; a browser IP fix abroad is not.
    expect(assessFix({ latitude: 51.5, longitude: -0.12, accuracyM: 20 }).ok)
      .toBe(false);
    expect(isInGhana({ latitude: 0, longitude: 0 })).toBe(false);
  });
  it("nearest preset area labels Teshie/Nungua pins", () => {
    expect(nearestPresetArea(TESHIE).area).toBe("Teshie");
    expect(nearestPresetArea({ latitude: 5.603, longitude: -0.083 }).area)
      .toBe("Nungua");
  });
});
