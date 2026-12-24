import { describe, expect, it, vi } from "vitest";
import {
  createReverseGeocoder, labelFromNominatim, sampleReverseLabel,
} from "../lib/geocode";

const OSU = { latitude: 5.556, longitude: -0.182 };
const LABADI = { latitude: 5.564, longitude: -0.143 };

const okJson = (body: unknown) => async () => ({
  ok: true, status: 200, json: async () => body,
});
const NOMINATIM_BODY = {
  display_name: "Oxford Street, Osu, Accra, Ghana",
  address: { road: "Oxford Street", suburb: "Osu", city: "Accra" },
};

describe("reverse geocode label parsing", () => {
  it("prefers road + area, falls back to display_name head, else null", () => {
    expect(labelFromNominatim(NOMINATIM_BODY)).toBe("Oxford Street, Osu");
    expect(labelFromNominatim({ address: { suburb: "Labadi" } })).toBe("Labadi");
    expect(labelFromNominatim({ display_name: "A, B, C, D" })).toBe("A, B, C");
    expect(labelFromNominatim({})).toBeNull();
    expect(labelFromNominatim(null)).toBeNull();
    expect(labelFromNominatim("nope")).toBeNull();
  });

  it("sample label (mock mode) names nearest pilot area, no network", () => {
    const r = sampleReverseLabel(OSU);
    expect(r.source).toBe("sample");
    expect(r.label).toMatch(/SAMPLE: near Osu/);
    expect(sampleReverseLabel(LABADI).label).toMatch(/Labadi/);
  });
});

describe("reverse geocoder debounce/cache/rate-limit/fallback", () => {
  it("debounces rapid pin moves into one request for the newest pin", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = vi.fn(async (_url: string) => okJson(NOMINATIM_BODY)());
      const geo = createReverseGeocoder({ fetchFn, debounceMs: 700, minIntervalMs: 0 });
      const p1 = geo.lookup(OSU);
      const p2 = geo.lookup({ latitude: 5.557, longitude: -0.181 });
      const p3 = geo.lookup(LABADI);
      await vi.advanceTimersByTimeAsync(700);
      const [r1, r2, r3] = await Promise.all([p1, p2, p3]);
      expect(fetchFn).toHaveBeenCalledTimes(1);
      expect(fetchFn.mock.calls[0][0]).toContain("lat=5.564000");
      expect(r1.label).toBe("Oxford Street, Osu"); // superseded callers get newest
      expect(r2).toEqual(r3);
    } finally { vi.useRealTimers(); }
  });

  it("caches by rounded coords: repeat lookup makes no second request", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = vi.fn(okJson(NOMINATIM_BODY));
      const geo = createReverseGeocoder({ fetchFn, debounceMs: 100, minIntervalMs: 0 });
      const first = geo.lookup(OSU);
      await vi.advanceTimersByTimeAsync(100);
      expect((await first).source).toBe("nominatim");
      // ~5 m away: same 4-decimal cache key.
      const second = await geo.lookup({ latitude: 5.55604, longitude: -0.18203 });
      expect(second).toEqual({ label: "Oxford Street, Osu", source: "cache" });
      expect(fetchFn).toHaveBeenCalledTimes(1);
      expect(geo.cacheSize()).toBe(1);
    } finally { vi.useRealTimers(); }
  });

  it("rate-limits: second distinct lookup waits >= minInterval", async () => {
    vi.useFakeTimers();
    try {
      let clock = 0;
      const fetchFn = vi.fn(okJson(NOMINATIM_BODY));
      const geo = createReverseGeocoder({
        fetchFn, debounceMs: 0, minIntervalMs: 1100,
        now: () => clock,
        sleep: async (ms) => { clock += ms; },
      });
      const first = geo.lookup(OSU);
      await vi.advanceTimersByTimeAsync(0);
      await first;
      expect(fetchFn).toHaveBeenCalledTimes(1);
      clock = 200; // only 200 ms after first request
      const second = geo.lookup(LABADI);
      await vi.advanceTimersByTimeAsync(0);
      await second;
      expect(fetchFn).toHaveBeenCalledTimes(2);
      expect(clock).toBeGreaterThanOrEqual(1100); // waited out the interval
    } finally { vi.useRealTimers(); }
  });

  it("falls back honestly on HTTP error / network failure / empty result", async () => {
    vi.useFakeTimers();
    try {
      const http429 = createReverseGeocoder({
        fetchFn: async () => ({ ok: false, status: 429, json: async () => ({}) }),
        debounceMs: 0, minIntervalMs: 0,
      });
      const p1 = http429.lookup(OSU);
      await vi.advanceTimersByTimeAsync(0);
      expect(await p1).toEqual({ label: null, source: "fallback" });

      const offline = createReverseGeocoder({
        fetchFn: async () => { throw new Error("offline"); },
        debounceMs: 0, minIntervalMs: 0,
      });
      const p2 = offline.lookup(OSU);
      await vi.advanceTimersByTimeAsync(0);
      expect(await p2).toEqual({ label: null, source: "fallback" });

      const empty = createReverseGeocoder({
        fetchFn: okJson({}), debounceMs: 0, minIntervalMs: 0,
      });
      const p3 = empty.lookup(OSU);
      await vi.advanceTimersByTimeAsync(0);
      expect(await p3).toEqual({ label: null, source: "fallback" });
    } finally { vi.useRealTimers(); }
  });
});
