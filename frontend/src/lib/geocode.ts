/**
 * Reverse geocoding for pin-drop display (F2).
 *
 * Live mode: OpenStreetMap Nominatim public instance, used within its usage
 * policy — debounced (only after the pin settles), cached (rounded coords),
 * serialised with >=1 s between requests, no bulk/autocomplete use, and
 * attribution shown wherever the label appears. Production volume should
 * self-host Nominatim or use a paid provider (VITE_NOMINATIM_URL override).
 *
 * Mock mode: NO network (F1 rule). Returns a deterministic SAMPLE label
 * from the nearest preset pilot area instead.
 *
 * Failure is honest: label = null and the UI falls back to the manual
 * landmark / GhanaPost fields, which remain the rider's real directions.
 */
import { PRESET_PLACES } from "./geofence";
import { haversineM, type LatLng } from "./pricing";

export const NOMINATIM_ATTRIBUTION = "Address © OpenStreetMap contributors (Nominatim)";
export const DEFAULT_NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse";

export interface ReverseGeocodeResult {
  /** Short human label, or null when unavailable (use manual fields). */
  label: string | null;
  source: "nominatim" | "cache" | "sample" | "fallback";
}

type FetchFn = (url: string, init?: RequestInit) => Promise<{
  ok: boolean; status: number; json: () => Promise<unknown>;
}>;

export interface ReverseGeocoderOptions {
  fetchFn?: FetchFn;
  baseUrl?: string;
  /** Wait this long after the last call before hitting the network. */
  debounceMs?: number;
  /** Minimum gap between network requests (Nominatim policy: 1 req/s). */
  minIntervalMs?: number;
  /** Cache key precision: coords rounded to this many decimals (~11 m at 4). */
  cacheDecimals?: number;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
}

const cacheKey = (p: LatLng, decimals: number) =>
  `${p.latitude.toFixed(decimals)},${p.longitude.toFixed(decimals)}`;

/** Short label from a Nominatim reverse response; null if unusable. */
export function labelFromNominatim(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const b = body as { display_name?: unknown; address?: Record<string, unknown> };
  const addr = b.address ?? {};
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = addr[k];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
    return null;
  };
  const road = pick("road", "pedestrian", "footway", "path");
  const area = pick("suburb", "neighbourhood", "city_district", "town", "city");
  if (road && area && road !== area) return `${road}, ${area}`;
  if (road || area) return road ?? area;
  if (typeof b.display_name === "string" && b.display_name.trim())
    return b.display_name.split(",").slice(0, 3).join(",").trim();
  return null;
}

export interface ReverseGeocoder {
  /** Debounced + cached + rate-limited lookup. Superseded calls resolve
   *  with the newest result so callers never render a stale pin's label. */
  lookup(point: LatLng): Promise<ReverseGeocodeResult>;
  cacheSize(): number;
  clearCache(): void;
}

export function createReverseGeocoder(options: ReverseGeocoderOptions = {}): ReverseGeocoder {
  const fetchFn: FetchFn = options.fetchFn ??
    ((url, init) => fetch(url, init) as ReturnType<FetchFn>);
  const baseUrl = options.baseUrl ?? DEFAULT_NOMINATIM_URL;
  const debounceMs = options.debounceMs ?? 700;
  const minIntervalMs = options.minIntervalMs ?? 1100;
  const decimals = options.cacheDecimals ?? 4;
  const now = options.now ?? Date.now;
  const sleep = options.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)));

  const cache = new Map<string, string | null>();
  let lastRequestAt = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let pending: { point: LatLng; resolvers: Array<(r: ReverseGeocodeResult) => void> } | null = null;
  let inFlight: Promise<void> | null = null;

  async function fetchLabel(point: LatLng): Promise<ReverseGeocodeResult> {
    const key = cacheKey(point, decimals);
    if (cache.has(key)) return { label: cache.get(key) ?? null, source: "cache" };
    const wait = lastRequestAt + minIntervalMs - now();
    if (wait > 0) await sleep(wait);
    lastRequestAt = now();
    try {
      const url = `${baseUrl}?format=jsonv2&lat=${point.latitude.toFixed(6)}` +
        `&lon=${point.longitude.toFixed(6)}&zoom=17&addressdetails=1`;
      const res = await fetchFn(url, { headers: { Accept: "application/json" } });
      if (!res.ok) return { label: null, source: "fallback" }; // 429/5xx: do not retry-storm
      const label = labelFromNominatim(await res.json());
      cache.set(key, label);
      return { label, source: label ? "nominatim" : "fallback" };
    } catch {
      return { label: null, source: "fallback" }; // offline etc: manual fields remain
    }
  }

  function flush() {
    timer = null;
    const job = pending;
    pending = null;
    if (!job) return;
    const run = async () => {
      if (inFlight) await inFlight; // serialise: never parallel Nominatim calls
      const result = await fetchLabel(job.point);
      job.resolvers.forEach((r) => r(result));
    };
    inFlight = run().finally(() => { inFlight = null; });
  }

  return {
    lookup(point) {
      const key = cacheKey(point, decimals);
      if (cache.has(key))
        return Promise.resolve({ label: cache.get(key) ?? null, source: "cache" as const });
      return new Promise<ReverseGeocodeResult>((resolve) => {
        if (pending) {
          pending.point = point; // newest pin wins; earlier callers get its label
          pending.resolvers.push(resolve);
        } else {
          pending = { point, resolvers: [resolve] };
        }
        if (timer) clearTimeout(timer);
        timer = setTimeout(flush, debounceMs);
      });
    },
    cacheSize: () => cache.size,
    clearCache: () => cache.clear(),
  };
}

/** Mock-mode label: nearest preset pilot area, clearly a sample. No network. */
export function sampleReverseLabel(point: LatLng): ReverseGeocodeResult {
  let best: (typeof PRESET_PLACES)[number] | null = null;
  let bestM = Infinity;
  for (const place of PRESET_PLACES) {
    const m = haversineM(point, place);
    if (m < bestM) { bestM = m; best = place; }
  }
  if (!best) return { label: null, source: "fallback" };
  const km = (bestM / 1000).toFixed(1);
  return { label: `SAMPLE: near ${best.label} (${km} km)`, source: "sample" };
}
