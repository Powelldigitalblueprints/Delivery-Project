import { describe, expect, it } from "vitest";
import { easeInOut, mockRiderAt } from "../lib/mockRider";
import { parseTrackingMessage, trackingSocketUrl } from "../lib/trackingSocket";
import { createMockApi, MOCK_OTP } from "../api/mock";
import { haversineM } from "../lib/pricing";

const OSU = { latitude: 5.556, longitude: -0.182 };
const LABADI = { latitude: 5.564, longitude: -0.143 };
const TRIP = { pickup: OSU, dropoff: LABADI, durationMs: 240_000, deliveredHoldMs: 30_000 };

describe("mock rider interpolation (SAMPLE simulation)", () => {
  it("starts at pickup, ends delivered at dropoff, then loops", () => {
    const start = mockRiderAt(0, TRIP);
    expect(start.position).toEqual(OSU);
    expect(start.status).toBe("EN_ROUTE");
    expect(start.fraction).toBe(0);

    const done = mockRiderAt(240_000, TRIP);
    expect(done.position).toEqual(LABADI);
    expect(done.status).toBe("DELIVERED");
    expect(done.isTerminal).toBe(true);
    expect(done.etaMinutes).toBeNull();

    // After the delivered hold the demo loops back to pickup.
    const looped = mockRiderAt(270_000, TRIP);
    expect(looped.position).toEqual(OSU);
    expect(looped.status).toBe("EN_ROUTE");
  });

  it("moves monotonically toward dropoff with shrinking ETA", () => {
    let lastDist = Infinity;
    let lastEta = Infinity;
    for (const t of [0, 60_000, 120_000, 180_000, 220_000]) {
      const s = mockRiderAt(t, TRIP);
      const dist = haversineM(s.position, LABADI);
      expect(dist).toBeLessThanOrEqual(lastDist);
      expect(s.etaMinutes!).toBeLessThanOrEqual(lastEta);
      lastDist = dist; lastEta = s.etaMinutes!;
    }
    const mid = mockRiderAt(120_000, TRIP);
    expect(mid.fraction).toBeCloseTo(0.5, 5); // ease-in-out midpoint
    expect(haversineM(mid.position, OSU)).toBeGreaterThan(1000);
  });

  it("arriving state near the end; easing is symmetric and clamped", () => {
    expect(mockRiderAt(230_000, TRIP).status).toBe("ARRIVING_DROPOFF");
    expect(easeInOut(0)).toBe(0);
    expect(easeInOut(1)).toBe(1);
    expect(easeInOut(0.5)).toBeCloseTo(0.5, 10);
    expect(easeInOut(-3)).toBe(0);
    expect(easeInOut(7)).toBe(1);
  });

  it("mock API tracking carries sample pins + moving rider; OTP preserved", async () => {
    const api = createMockApi();
    await expect(api.verifyPhone("+233240000000", MOCK_OTP)).resolves.toBeTruthy();
    expect(MOCK_OTP).toBe("123456");
    const t1 = await api.getTracking("sample-token");
    expect(t1.pickup).toEqual(OSU);
    expect(t1.dropoff).toEqual(LABADI);
    expect(t1.position).not.toBeNull();
    expect(t1.position!.is_stale).toBe(false);
    expect(["EN_ROUTE", "ARRIVING_DROPOFF", "DELIVERED"]).toContain(t1.status);
    const sender = await api.getSenderTracking("any-order");
    expect(sender.pickup_area).toBe("Osu");
    expect(sender.task_id).toBeTruthy();
  });
});

describe("tracking WebSocket contract helpers", () => {
  it("builds ws/wss URLs from the REST base with share token", () => {
    expect(trackingSocketUrl("http://localhost:8000/api/v1", "task-1", "tok en"))
      .toBe("ws://localhost:8000/api/v1/deliveries/task-1/track?share_token=tok%20en");
    expect(trackingSocketUrl("https://api.example.com/api/v1/", "task-2"))
      .toBe("wss://api.example.com/api/v1/deliveries/task-2/track");
  });

  it("parses snapshot/location frames, rejects junk", () => {
    const data = { reference: "YKP-1", status: "EN_ROUTE" };
    expect(parseTrackingMessage(JSON.stringify({ type: "snapshot", data })))
      .toEqual({ type: "snapshot", data });
    expect(parseTrackingMessage({ type: "rider_location", data })?.type)
      .toBe("rider_location");
    expect(parseTrackingMessage("not json")).toBeNull();
    expect(parseTrackingMessage({ type: "ping", data })).toBeNull();
    expect(parseTrackingMessage({ type: "snapshot", data: { status: 3 } })).toBeNull();
    expect(parseTrackingMessage(null)).toBeNull();
  });
});
