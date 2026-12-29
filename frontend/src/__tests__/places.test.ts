import { describe, expect, it, vi } from "vitest";
import {
  ACCRA_VIEWBOX, accountPlaceWithLabel, addSavedPlace,
  addressToSavedPlace, buildNominatimSearchUrl,
  createAddressSearcher, createSavedPlacesStore, devicePlacesToSync,
  hasSyncContact, MAX_SAVED_PLACES, mergeSavedPlaces,
  parseNominatimSearch, parseSavedPlaces, removeSavedPlace,
  sampleAddressSuggestions, savedPlaceToAddressPayload,
  validateSavedPlaceInput,
  type SavedPlace, type SavedPlaceInput, type StorageLike,
} from "../lib/places";

const SEARCH_BODY = [
  {
    place_id: 123, lat: "5.5560", lon: "-0.1820",
    display_name: "Oxford Street, Osu, Accra, Ghana",
    address: { road: "Oxford Street", suburb: "Osu", city: "Accra" },
  },
  {
    place_id: 124, lat: "5.6037", lon: "-0.1870", name: "Accra Mall",
    display_name: "Accra Mall, Spintex Road, Accra, Ghana",
    address: { road: "Spintex Road", house_number: "1", city: "Accra" },
  },
];

const okJson = (body: unknown) => async () => ({
  ok: true, status: 200, json: async () => body,
});

describe("nominatim search url + parsing", () => {
  it("biases to Accra/Ghana with a small limit", () => {
    const url = buildNominatimSearchUrl(
      "https://nominatim.openstreetmap.org/search", "  oxford street ");
    const parsed = new URL(url);
    expect(parsed.searchParams.get("q")).toBe("oxford street");
    expect(parsed.searchParams.get("countrycodes")).toBe("gh");
    expect(parsed.searchParams.get("viewbox")).toBe(ACCRA_VIEWBOX);
    expect(parsed.searchParams.get("bounded")).toBe("0");
    expect(parsed.searchParams.get("limit")).toBe("5");
    expect(parsed.searchParams.get("addressdetails")).toBe("1");
  });

  it("parses name/road/area and coords for pin + address fields", () => {
    const [osu, mall] = parseNominatimSearch(SEARCH_BODY);
    expect(osu).toMatchObject({
      addressText: "Oxford Street", area: "Osu",
      latitude: 5.556, longitude: -0.182, source: "nominatim",
    });
    expect(mall.addressText).toBe("Accra Mall"); // name beats road
    expect(mall.area).toBe("Accra");
    expect(mall.label).toContain("Spintex Road");
  });

  it("drops invalid, out-of-Ghana and duplicate rows; tolerates junk", () => {
    expect(parseNominatimSearch(null)).toEqual([]);
    expect(parseNominatimSearch({})).toEqual([]);
    expect(parseNominatimSearch([
      { lat: "51.5", lon: "-0.12", display_name: "London, UK" },
      { lat: "nope", lon: "-0.18", display_name: "Broken" },
      { lat: "5.556", lon: "-0.182" }, // no name/address/display_name
      ...SEARCH_BODY, ...SEARCH_BODY, // duplicates collapse
    ])).toHaveLength(2);
  });

  it("falls back to Custom pin area and display_name head", () => {
    const [row] = parseNominatimSearch([{
      lat: "5.65", lon: "-0.20", display_name: "Some Junction, Ghana",
      address: {},
    }]);
    expect(row.addressText).toBe("Some Junction");
    expect(row.area).toBe("Custom pin");
  });

  it("sample suggestions (mock mode) match preset pilot areas only", () => {
    expect(sampleAddressSuggestions("osu")[0]).toMatchObject({
      area: "Osu", source: "sample",
    });
    expect(sampleAddressSuggestions("osu")[0].label).toMatch(/^SAMPLE:/);
    expect(sampleAddressSuggestions("kumasi")).toEqual([]);
    expect(sampleAddressSuggestions("os")).toEqual([]); // below minimum
  });
});

describe("address searcher debounce/cache/rate-limit/fallback", () => {
  it("debounces rapid typing into one request for the newest query", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = vi.fn(async (_url: string) => okJson(SEARCH_BODY)());
      const searcher = createAddressSearcher({
        fetchFn, debounceMs: 900, minIntervalMs: 0 });
      const p1 = searcher.search("oxf");
      const p2 = searcher.search("oxford");
      const p3 = searcher.search("oxford street");
      await vi.advanceTimersByTimeAsync(899);
      expect(fetchFn).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      const [r1, , r3] = await Promise.all([p1, p2, p3]);
      expect(fetchFn).toHaveBeenCalledTimes(1);
      expect(fetchFn.mock.calls[0][0]).toContain("q=oxford+street");
      expect(r1).toEqual(r3); // superseded callers get newest result
      expect(r3).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });

  it("never searches below the minimum length, and cancels queued search", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = vi.fn(okJson(SEARCH_BODY));
      const searcher = createAddressSearcher({
        fetchFn, debounceMs: 900, minIntervalMs: 0 });
      expect(await searcher.search("os")).toEqual([]);
      const queued = searcher.search("oxford");
      expect(await searcher.search("ox")).toEqual([]); // deleted back
      expect(await queued).toEqual([]);
      await vi.advanceTimersByTimeAsync(5000);
      expect(fetchFn).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  it("caches by normalised query", async () => {
    vi.useFakeTimers();
    try {
      const fetchFn = vi.fn(okJson(SEARCH_BODY));
      const searcher = createAddressSearcher({
        fetchFn, debounceMs: 100, minIntervalMs: 0 });
      const first = searcher.search("Oxford Street");
      await vi.advanceTimersByTimeAsync(100);
      expect(await first).toHaveLength(2);
      expect(await searcher.search("  oxford   street ")).toHaveLength(2);
      expect(fetchFn).toHaveBeenCalledTimes(1);
      expect(searcher.cacheSize()).toBe(1);
    } finally { vi.useRealTimers(); }
  });

  it("rate-limits distinct searches to >= minInterval apart", async () => {
    vi.useFakeTimers();
    try {
      let clock = 0;
      const fetchFn = vi.fn(okJson(SEARCH_BODY));
      const searcher = createAddressSearcher({
        fetchFn, debounceMs: 0, minIntervalMs: 1100,
        now: () => clock,
        sleep: async (ms) => { clock += ms; },
      });
      const first = searcher.search("oxford");
      await vi.advanceTimersByTimeAsync(0);
      await first;
      clock = 200;
      const second = searcher.search("spintex");
      await vi.advanceTimersByTimeAsync(0);
      await second;
      expect(fetchFn).toHaveBeenCalledTimes(2);
      expect(clock).toBeGreaterThanOrEqual(1100);
    } finally { vi.useRealTimers(); }
  });

  it("resolves null (unavailable) on HTTP error/offline, [] on no matches", async () => {
    vi.useFakeTimers();
    try {
      const limited = createAddressSearcher({
        fetchFn: async () => ({ ok: false, status: 429, json: async () => ({}) }),
        debounceMs: 0, minIntervalMs: 0,
      });
      const p1 = limited.search("oxford");
      await vi.advanceTimersByTimeAsync(0);
      expect(await p1).toBeNull();
      expect(limited.cacheSize()).toBe(0); // failures are not cached

      const offline = createAddressSearcher({
        fetchFn: async () => { throw new Error("offline"); },
        debounceMs: 0, minIntervalMs: 0,
      });
      const p2 = offline.search("oxford");
      await vi.advanceTimersByTimeAsync(0);
      expect(await p2).toBeNull();

      const empty = createAddressSearcher({
        fetchFn: okJson([]), debounceMs: 0, minIntervalMs: 0,
      });
      const p3 = empty.search("nowhere place");
      await vi.advanceTimersByTimeAsync(0);
      expect(await p3).toEqual([]);
    } finally { vi.useRealTimers(); }
  });
});

const HOME: SavedPlaceInput = {
  label: "Home", addressText: "Oxford Street", area: "Osu",
  latitude: 5.556, longitude: -0.182, landmark: "Opposite the pharmacy",
};
const SHOP: SavedPlaceInput = {
  label: "Shop", addressText: "Labadi", area: "Labadi",
  latitude: 5.564, longitude: -0.143, landmark: null,
};

describe("saved places pure logic", () => {
  it("validates label/address/Ghana coords", () => {
    expect(validateSavedPlaceInput(HOME)).toBeNull();
    expect(validateSavedPlaceInput({ ...HOME, label: " " })).toMatch(/name/);
    expect(validateSavedPlaceInput({ ...HOME, label: "x".repeat(41) }))
      .toMatch(/too long/);
    expect(validateSavedPlaceInput({ ...HOME, addressText: "" }))
      .toMatch(/address/);
    expect(validateSavedPlaceInput(
      { ...HOME, latitude: 51.5, longitude: -0.12 })).toMatch(/outside Ghana/);
  });

  it("adds newest first, replaces same name, caps the list", () => {
    let places = addSavedPlace([], HOME, "id-1", 1000);
    places = addSavedPlace(places, SHOP, "id-2", 2000);
    expect(places.map((p) => p.label)).toEqual(["Shop", "Home"]);
    places = addSavedPlace(places,
      { ...HOME, label: "home", addressText: "New Home Address" },
      "id-3", 3000);
    expect(places).toHaveLength(2); // replaced, not duplicated
    expect(places[0].addressText).toBe("New Home Address");
    expect(() => addSavedPlace([], { ...HOME, label: "" }, "x", 0))
      .toThrow(/name/);

    let many: SavedPlace[] = [];
    for (let i = 0; i < MAX_SAVED_PLACES + 5; i++)
      many = addSavedPlace(many, { ...HOME, label: `Place ${i}` },
        `id-${i}`, i);
    expect(many).toHaveLength(MAX_SAVED_PLACES);
    expect(many[0].label).toBe(`Place ${MAX_SAVED_PLACES + 4}`);
  });

  it("removes by id and parses stored JSON tolerantly", () => {
    const places = addSavedPlace(
      addSavedPlace([], HOME, "id-1", 1000), SHOP, "id-2", 2000);
    expect(removeSavedPlace(places, "id-1").map((p) => p.label))
      .toEqual(["Shop"]);
    expect(parseSavedPlaces(null)).toEqual([]);
    expect(parseSavedPlaces("not json")).toEqual([]);
    expect(parseSavedPlaces(JSON.stringify([
      ...places,
      { label: "Broken" },
      { ...HOME, id: "id-1" }, // duplicate id dropped
      { ...HOME, id: "id-9", latitude: 51.5, longitude: -0.12 },
    ]))).toHaveLength(2);
    expect(parseSavedPlaces(JSON.stringify(places))).toEqual(places);
  });
});

describe("saved places store (localStorage)", () => {
  function fakeStorage(): StorageLike & { data: Map<string, string> } {
    const data = new Map<string, string>();
    return {
      data,
      getItem: (k) => data.get(k) ?? null,
      setItem: (k, v) => { data.set(k, v); },
      removeItem: (k) => { data.delete(k); },
    };
  }

  it("persists add/remove across store instances on the same device", () => {
    const storage = fakeStorage();
    let n = 0;
    const store = createSavedPlacesStore(
      storage, "test.key", () => `id-${++n}`, () => 5000);
    expect(store.list()).toEqual([]);
    store.add(HOME);
    store.add(SHOP);
    const reopened = createSavedPlacesStore(storage, "test.key");
    expect(reopened.list().map((p) => p.label)).toEqual(["Shop", "Home"]);
    expect(reopened.remove("id-1").map((p) => p.label)).toEqual(["Shop"]);
    expect(reopened.list()).toHaveLength(1);
  });

  it("surfaces storage failures honestly instead of pretending to save", () => {
    const blocked: StorageLike = {
      getItem: () => null,
      setItem: () => { throw new Error("quota"); },
      removeItem: () => undefined,
    };
    const store = createSavedPlacesStore(blocked, "test.key");
    expect(() => store.add(HOME)).toThrow(/Could not save on this device/);
    const noStorage = createSavedPlacesStore(null, "test.key");
    expect(noStorage.list()).toEqual([]);
    expect(() => noStorage.add(HOME)).toThrow(/unavailable/);
  });
});

describe("saved places account sync mapping", () => {
  const row = {
    id: "addr-1", user_id: "user-1", label: "Home",
    recipient_name: "Ama Serwaa", recipient_phone_e164: "+233241234567",
    address_line_1: "Oxford Street", address_line_2: null,
    area: "Osu", city: "Accra", region: "Greater Accra",
    country_code: "GH", postal_code: null,
    latitude: 5.556, longitude: -0.182, place_id: null,
    delivery_instructions: "Opposite the pharmacy",
    is_default: true, created_at: "2026-12-28T10:00:00Z",
    updated_at: "2026-12-28T10:00:00Z",
  };

  it("maps a backend address to an account place with its contact", () => {
    expect(addressToSavedPlace(row)).toMatchObject({
      id: "addr-1", label: "Home", addressText: "Oxford Street",
      area: "Osu", landmark: "Opposite the pharmacy",
      source: "account", contactName: "Ama Serwaa",
      contactPhone: "+233241234567",
    });
  });

  it("drops backend rows that cannot be reused as a place", () => {
    expect(addressToSavedPlace({ ...row, latitude: null })).toBeNull();
    expect(addressToSavedPlace(
      { ...row, latitude: 51.5, longitude: -0.12 })).toBeNull();
    expect(addressToSavedPlace(
      { ...row, address_line_1: " " })).toBeNull();
  });

  it("builds the backend payload only with a real contact", () => {
    const contact = { name: " Ama Serwaa ", phone: "+233241234567" };
    expect(hasSyncContact(contact)).toBe(true);
    expect(hasSyncContact({ name: "", phone: "+233241234567" })).toBe(false);
    expect(hasSyncContact({ name: "Ama", phone: "0241234567" })).toBe(false);
    expect(hasSyncContact(null)).toBe(false);
    expect(savedPlaceToAddressPayload(HOME, contact)).toMatchObject({
      label: "Home", recipient_name: "Ama Serwaa",
      recipient_phone: "+233241234567",
      address_line_1: "Oxford Street", area: "Osu",
      city: "Accra", region: "Greater Accra", country_code: "GH",
      latitude: 5.556, longitude: -0.182,
      delivery_instructions: "Opposite the pharmacy",
    });
  });

  it("merges account + device, hiding only true synced duplicates", () => {
    const account = [addressToSavedPlace(row)!];
    const deviceCopy: SavedPlace = { ...HOME, id: "dev-1", createdAt: 1 };
    const deviceOnly: SavedPlace = { ...SHOP, id: "dev-2", createdAt: 2 };
    const sameNameDifferentPlace: SavedPlace = {
      ...HOME, id: "dev-3", createdAt: 3, addressText: "Other Street",
    };
    const merged = mergeSavedPlaces(
      account, [deviceCopy, deviceOnly, sameNameDifferentPlace]);
    expect(merged.map((p) => [p.id, p.source])).toEqual([
      ["addr-1", "account"], ["dev-2", "device"], ["dev-3", "device"],
    ]);
    expect(devicePlacesToSync(account, [deviceCopy, deviceOnly])
      .map((p) => p.id)).toEqual(["dev-2"]);
    expect(accountPlaceWithLabel(account, " home ")?.id).toBe("addr-1");
    expect(accountPlaceWithLabel(account, "Shop")).toBeNull();
  });
});
