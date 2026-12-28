/**
 * Address search + saved places for booking (P3).
 *
 * Search: OpenStreetMap Nominatim `/search`, biased to Accra/Ghana
 * (countrycodes=gh + Accra viewbox, bounded=0 so the rest of Ghana still
 * matches). Requests are kept as light as the public instance requires:
 * minimum 3 characters, 900 ms debounce (typing never fires a request per
 * keystroke), serialised with >=1.1 s between network calls, results
 * cached by normalised query, limit 5, and attribution shown wherever
 * results appear. Even so, the OSMF Nominatim usage policy does not
 * support client-side autocomplete at production volume — before real
 * traffic, point VITE_NOMINATIM_SEARCH_URL at a self-hosted Nominatim or
 * a paid geocoding provider (same caveat as reverse geocoding in
 * lib/geocode). Failure is honest: search resolves null and the manual
 * address/landmark fields + map pin remain fully usable.
 *
 * Mock mode: NO network. Suggestions come from the preset pilot areas and
 * are labelled SAMPLE, mirroring sampleReverseLabel.
 *
 * Saved places: synced to the account via the backend
 * /customers/me/addresses endpoints when signed in, so they follow the
 * user across devices. This browser's localStorage copy remains as an
 * honest fallback: places saved before sync existed, saved while
 * offline, or saved without the contact name/phone the backend schema
 * requires stay device-only and are labelled as such until the user
 * syncs them. Nothing is uploaded silently and nothing device-only is
 * ever presented as synced. The UI only offers saving to signed-in
 * users.
 */
import { PRESET_PLACES } from "./geofence";
import { isInGhana } from "./geo";
import type { CustomerAddress, CustomerAddressCreate } from "../api/types";

export const DEFAULT_NOMINATIM_SEARCH_URL =
  "https://nominatim.openstreetmap.org/search";
/** Accra bias box for Nominatim viewbox: left,top,right,bottom (lng/lat). */
export const ACCRA_VIEWBOX = "-0.35,5.75,0.05,5.45";
export const MIN_SEARCH_QUERY_LENGTH = 3;
export const MAX_SAVED_PLACES = 20;
export const SAVED_PLACES_KEY = "yenkopa.saved_places.v1";

export interface AddressSuggestion {
  id: string;
  /** Full display label for the suggestion list. */
  label: string;
  /** Short address written into the booking address field on select. */
  addressText: string;
  /** Area written into the booking area field on select. */
  area: string;
  latitude: number;
  longitude: number;
  source: "nominatim" | "sample";
}

export const normalizeQuery = (q: string): string =>
  q.trim().replace(/\s+/g, " ").toLowerCase();

/** Nominatim search URL: Ghana-only, Accra-biased, small result set. */
export function buildNominatimSearchUrl(
  baseUrl: string, query: string, limit = 5,
): string {
  const params = new URLSearchParams({
    format: "jsonv2",
    q: query.trim(),
    limit: String(limit),
    addressdetails: "1",
    countrycodes: "gh",
    viewbox: ACCRA_VIEWBOX,
    bounded: "0", // bias towards Accra, do not hard-restrict to the box
    dedupe: "1",
  });
  const sep = baseUrl.includes("?") ? "&" : "?";
  return `${baseUrl}${sep}${params.toString()}`;
}

const str = (v: unknown): string | null =>
  typeof v === "string" && v.trim() ? v.trim() : null;

/** Parse a Nominatim /search response; drops unusable/out-of-Ghana rows. */
export function parseNominatimSearch(body: unknown): AddressSuggestion[] {
  if (!Array.isArray(body)) return [];
  const out: AddressSuggestion[] = [];
  const seen = new Set<string>();
  for (const item of body) {
    if (!item || typeof item !== "object") continue;
    const it = item as Record<string, unknown>;
    const latitude = Number(it.lat);
    const longitude = Number(it.lon);
    if (!isInGhana({ latitude, longitude })) continue;
    const addr = (it.address && typeof it.address === "object"
      ? it.address : {}) as Record<string, unknown>;
    const displayName = str(it.display_name);
    const road = str(addr.road) ?? str(addr.pedestrian) ?? str(addr.footway);
    const house = str(addr.house_number);
    const addressText = str(it.name)
      ?? (road ? (house ? `${house} ${road}` : road) : null)
      ?? displayName?.split(",")[0]?.trim()
      ?? null;
    if (!addressText) continue;
    const area = str(addr.suburb) ?? str(addr.neighbourhood)
      ?? str(addr.city_district) ?? str(addr.town) ?? str(addr.city)
      ?? "Custom pin";
    const label = displayName ?? `${addressText}, ${area}`;
    const dedupeKey =
      `${addressText.toLowerCase()}@${latitude.toFixed(4)},${longitude.toFixed(4)}`;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    const placeId = it.place_id != null ? String(it.place_id) : null;
    out.push({
      id: placeId ?? dedupeKey,
      label, addressText, area, latitude, longitude,
      source: "nominatim",
    });
  }
  return out;
}

/** Mock-mode suggestions: preset pilot areas only, clearly SAMPLE. */
export function sampleAddressSuggestions(query: string): AddressSuggestion[] {
  const q = normalizeQuery(query);
  if (q.length < MIN_SEARCH_QUERY_LENGTH) return [];
  return PRESET_PLACES
    .filter((p) => p.label.toLowerCase().includes(q)
      || p.area.toLowerCase().includes(q))
    .map((p) => ({
      id: `sample-${p.area}`,
      label: `SAMPLE: ${p.label}, Accra`,
      addressText: p.label,
      area: p.area,
      latitude: p.latitude,
      longitude: p.longitude,
      source: "sample" as const,
    }));
}

type FetchFn = (url: string, init?: RequestInit) => Promise<{
  ok: boolean; status: number; json: () => Promise<unknown>;
}>;

export interface AddressSearcherOptions {
  fetchFn?: FetchFn;
  baseUrl?: string;
  /** Wait this long after the last keystroke before hitting the network. */
  debounceMs?: number;
  /** Minimum gap between network requests (Nominatim policy: 1 req/s). */
  minIntervalMs?: number;
  limit?: number;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
}

export interface AddressSearcher {
  /**
   * Debounced + cached + rate-limited search. Resolves [] for queries
   * under the minimum length or with no matches, and null when the
   * lookup is unavailable (offline / HTTP error) so the UI can say so
   * honestly instead of pretending there are no matches. Superseded
   * calls resolve with the newest query's result; callers should still
   * guard against rendering results for a query the user has moved past.
   */
  search(query: string): Promise<AddressSuggestion[] | null>;
  cacheSize(): number;
  clearCache(): void;
}

export function createAddressSearcher(
  options: AddressSearcherOptions = {},
): AddressSearcher {
  const fetchFn: FetchFn = options.fetchFn ??
    ((url, init) => fetch(url, init) as ReturnType<FetchFn>);
  const baseUrl = options.baseUrl ?? DEFAULT_NOMINATIM_SEARCH_URL;
  const debounceMs = options.debounceMs ?? 900;
  const minIntervalMs = options.minIntervalMs ?? 1100;
  const limit = options.limit ?? 5;
  const now = options.now ?? Date.now;
  const sleep = options.sleep ??
    ((ms) => new Promise((r) => setTimeout(r, ms)));

  const cache = new Map<string, AddressSuggestion[]>();
  let lastRequestAt = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let pending: {
    query: string;
    resolvers: Array<(r: AddressSuggestion[] | null) => void>;
  } | null = null;
  let inFlight: Promise<void> | null = null;

  async function fetchSuggestions(
    query: string,
  ): Promise<AddressSuggestion[] | null> {
    const key = normalizeQuery(query);
    const cached = cache.get(key);
    if (cached) return cached;
    const wait = lastRequestAt + minIntervalMs - now();
    if (wait > 0) await sleep(wait);
    lastRequestAt = now();
    try {
      const res = await fetchFn(buildNominatimSearchUrl(baseUrl, query, limit),
        { headers: { Accept: "application/json" } });
      if (!res.ok) return null; // 429/5xx: do not retry-storm, do not cache
      const results = parseNominatimSearch(await res.json());
      cache.set(key, results);
      return results;
    } catch {
      return null; // offline/CSP/etc: manual fields + pin remain
    }
  }

  function flush() {
    timer = null;
    const job = pending;
    pending = null;
    if (!job) return;
    const run = async () => {
      if (inFlight) await inFlight; // serialise: never parallel calls
      const result = await fetchSuggestions(job.query);
      job.resolvers.forEach((r) => r(result));
    };
    inFlight = run().finally(() => { inFlight = null; });
  }

  return {
    search(query) {
      if (normalizeQuery(query).length < MIN_SEARCH_QUERY_LENGTH) {
        // User deleted back below the minimum: cancel any queued search
        // so it never reaches the network.
        if (timer) { clearTimeout(timer); timer = null; }
        const job = pending;
        pending = null;
        job?.resolvers.forEach((r) => r([]));
        return Promise.resolve([]);
      }
      const cached = cache.get(normalizeQuery(query));
      if (cached) return Promise.resolve(cached);
      return new Promise<AddressSuggestion[] | null>((resolve) => {
        if (pending) {
          pending.query = query; // newest query wins
          pending.resolvers.push(resolve);
        } else {
          pending = { query, resolvers: [resolve] };
        }
        if (timer) clearTimeout(timer);
        timer = setTimeout(flush, debounceMs);
      });
    },
    cacheSize: () => cache.size,
    clearCache: () => cache.clear(),
  };
}

/* ------------- Saved places (account-synced + device) ------------- */

export interface SavedPlace {
  id: string;
  /** User's name for the place, e.g. "Home", "Shop". */
  label: string;
  addressText: string;
  area: string;
  latitude: number;
  longitude: number;
  landmark: string | null;
  createdAt: number;
  /** "account" = stored on the backend and visible on other devices;
   *  "device"/undefined = this browser's localStorage only. */
  source?: "account" | "device";
  /** Contact stored with the place. The backend address schema requires
   *  a recipient name + phone, so a device place without them cannot
   *  sync until the user supplies them (booking form sender fields). */
  contactName?: string | null;
  contactPhone?: string | null;
}

export type SavedPlaceInput = Omit<SavedPlace, "id" | "createdAt">;

/** Human-readable validation error, or null when the input is saveable. */
export function validateSavedPlaceInput(
  input: SavedPlaceInput,
): string | null {
  if (!input.label.trim()) return "Give the place a name, e.g. Home or Shop.";
  if (input.label.trim().length > 40)
    return "Place name is too long (40 characters max).";
  if (!input.addressText.trim())
    return "Add an address first, then save the place.";
  if (!isInGhana(input))
    return "That pin is outside Ghana, so it cannot be saved.";
  return null;
}

const cleanInput = (input: SavedPlaceInput): SavedPlaceInput => ({
  label: input.label.trim(),
  addressText: input.addressText.trim(),
  area: input.area.trim() || "Custom pin",
  latitude: input.latitude,
  longitude: input.longitude,
  landmark: input.landmark?.trim() ? input.landmark.trim() : null,
  contactName: input.contactName?.trim() ? input.contactName.trim() : null,
  contactPhone: input.contactPhone?.trim() ? input.contactPhone.trim() : null,
});

/**
 * Add (or replace, when the name already exists ignoring case) a saved
 * place. Newest first, capped at MAX_SAVED_PLACES. Throws with a
 * user-readable message on invalid input.
 */
export function addSavedPlace(
  places: readonly SavedPlace[],
  input: SavedPlaceInput,
  id: string,
  createdAt: number,
): SavedPlace[] {
  const error = validateSavedPlaceInput(input);
  if (error) throw new Error(error);
  const clean = cleanInput(input);
  const rest = places.filter(
    (p) => p.label.toLowerCase() !== clean.label.toLowerCase());
  return [{ ...clean, id, createdAt }, ...rest].slice(0, MAX_SAVED_PLACES);
}

export function removeSavedPlace(
  places: readonly SavedPlace[], id: string,
): SavedPlace[] {
  return places.filter((p) => p.id !== id);
}

/** Tolerant parse of stored JSON: anything malformed is dropped. */
export function parseSavedPlaces(raw: string | null): SavedPlace[] {
  if (!raw) return [];
  let body: unknown;
  try { body = JSON.parse(raw); } catch { return []; }
  if (!Array.isArray(body)) return [];
  const out: SavedPlace[] = [];
  const seen = new Set<string>();
  for (const item of body) {
    if (!item || typeof item !== "object") continue;
    const it = item as Record<string, unknown>;
    const input: SavedPlaceInput = {
      label: typeof it.label === "string" ? it.label : "",
      addressText: typeof it.addressText === "string" ? it.addressText : "",
      area: typeof it.area === "string" ? it.area : "",
      latitude: Number(it.latitude),
      longitude: Number(it.longitude),
      landmark: typeof it.landmark === "string" ? it.landmark : null,
      contactName: typeof it.contactName === "string" ? it.contactName : null,
      contactPhone: typeof it.contactPhone === "string" ? it.contactPhone : null,
    };
    if (validateSavedPlaceInput(input)) continue;
    const id = typeof it.id === "string" && it.id ? it.id : null;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push({
      ...cleanInput(input),
      id,
      createdAt: Number.isFinite(Number(it.createdAt))
        ? Number(it.createdAt) : 0,
    });
    if (out.length >= MAX_SAVED_PLACES) break;
  }
  return out;
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function defaultStorage(): StorageLike | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null; // blocked cookies/storage: saving is simply unavailable
  }
}

export interface SavedPlacesStore {
  list(): SavedPlace[];
  /** Throws a user-readable Error when invalid or storage rejects it. */
  add(input: SavedPlaceInput): SavedPlace[];
  remove(id: string): SavedPlace[];
}

export function createSavedPlacesStore(
  storage: StorageLike | null = defaultStorage(),
  key: string = SAVED_PLACES_KEY,
  makeId: () => string = () =>
    globalThis.crypto?.randomUUID?.()
    ?? `place-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
  now: () => number = Date.now,
): SavedPlacesStore {
  const list = (): SavedPlace[] => {
    if (!storage) return [];
    try { return parseSavedPlaces(storage.getItem(key)); }
    catch { return []; }
  };
  const persist = (places: SavedPlace[]): SavedPlace[] => {
    if (!storage)
      throw new Error("Saving is unavailable in this browser right now.");
    try {
      storage.setItem(key, JSON.stringify(places));
    } catch {
      throw new Error(
        "Could not save on this device (storage full or blocked).");
    }
    return places;
  };
  return {
    list,
    add: (input) => persist(addSavedPlace(list(), input, makeId(), now())),
    remove: (id) => persist(removeSavedPlace(list(), id)),
  };
}

/* ---------------- Account sync mapping (pure) ---------------- */

/** Backend row -> booking place, or null when it cannot be reused as
 *  one (no pin, pin outside Ghana, blank address). Such rows are left
 *  untouched on the account; they simply do not appear as places. */
export function addressToSavedPlace(
  address: CustomerAddress,
): SavedPlace | null {
  if (address.latitude == null || address.longitude == null) return null;
  const input: SavedPlaceInput = {
    label: address.label,
    addressText: address.address_line_1,
    area: address.area,
    latitude: Number(address.latitude),
    longitude: Number(address.longitude),
    landmark: address.delivery_instructions,
    contactName: address.recipient_name,
    contactPhone: address.recipient_phone_e164,
  };
  if (validateSavedPlaceInput(input)) return null;
  const createdAt = Date.parse(address.created_at);
  return {
    ...cleanInput(input),
    id: address.id,
    createdAt: Number.isFinite(createdAt) ? createdAt : 0,
    source: "account",
  };
}

export interface PlaceContact { name: string; phone: string }

/** A place can sync only with the contact the backend schema requires.
 *  Phone must already be normalised (+233…); callers normalise first. */
export function hasSyncContact(
  contact: PlaceContact | null | undefined,
): contact is PlaceContact {
  return Boolean(contact?.name.trim()
    && /^\+233\d{9}$/.test(contact.phone.trim()));
}

/** Place + contact -> backend create/update payload. City/region are
 *  the Accra pilot zone the booking flow operates in; the backend
 *  requires both and the booking form does not collect them. */
export function savedPlaceToAddressPayload(
  input: SavedPlaceInput, contact: PlaceContact,
): CustomerAddressCreate {
  const clean = cleanInput(input);
  return {
    label: clean.label,
    recipient_name: contact.name.trim(),
    recipient_phone: contact.phone.trim(),
    address_line_1: clean.addressText.slice(0, 240),
    area: clean.area.slice(0, 120),
    city: "Accra",
    region: "Greater Accra",
    country_code: "GH",
    latitude: clean.latitude,
    longitude: clean.longitude,
    delivery_instructions: clean.landmark,
  };
}

const placeKey = (p: SavedPlaceInput): string =>
  `${p.label.trim().toLowerCase()}|${p.addressText.trim().toLowerCase()}`
  + `|${p.latitude.toFixed(5)},${p.longitude.toFixed(5)}`;

/**
 * One list for the UI: account places first (newest first), then
 * device-only places that are not already on the account (same name,
 * address and pin). A device copy of a synced place is hidden, not
 * deleted — deletion happens only after a confirmed sync of that
 * place, or when the user deletes it.
 */
export function mergeSavedPlaces(
  account: readonly SavedPlace[],
  device: readonly SavedPlace[],
): SavedPlace[] {
  const synced = new Set(account.map(placeKey));
  const deviceOnly = device
    .filter((p) => !synced.has(placeKey(p)))
    .map((p) => ({ ...p, source: "device" as const }));
  return [...account, ...deviceOnly].slice(0, MAX_SAVED_PLACES);
}

/** Device places still needing upload (not already on the account). */
export function devicePlacesToSync(
  account: readonly SavedPlace[],
  device: readonly SavedPlace[],
): SavedPlace[] {
  const synced = new Set(account.map(placeKey));
  return device.filter((p) => !synced.has(placeKey(p)));
}

/** Account row a save should update instead of creating a duplicate:
 *  same name, ignoring case (the replace semantics device saving had). */
export function accountPlaceWithLabel(
  account: readonly SavedPlace[], label: string,
): SavedPlace | null {
  const wanted = label.trim().toLowerCase();
  return account.find((p) => p.label.toLowerCase() === wanted) ?? null;
}
