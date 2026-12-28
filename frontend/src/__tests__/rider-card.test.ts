import { describe, expect, it } from "vitest";
import { createMockApi } from "../api/mock";
import {
  canRevealRiderContact, isActivelyAssigned, riderInitial, stablePhotoUrl,
} from "../lib/riderCard";

describe("rider card call reveal gating (D7)", () => {
  it("only the sender, only while actively assigned", () => {
    for (const s of ["ASSIGNED", "ARRIVING_PICKUP", "PICKED_UP", "EN_ROUTE",
      "ARRIVING_DROPOFF", "UNABLE_TO_DELIVER", "RETURNING"]) {
      expect(isActivelyAssigned(s)).toBe(true);
      expect(canRevealRiderContact("sender", s)).toBe(true);
      // Anonymous recipient share link: no viewer to log, no call.
      expect(canRevealRiderContact("recipient", s)).toBe(false);
    }
    for (const s of ["SEARCHING", "DELIVERED", "RETURNED",
      "CANCELLED_BY_SENDER", "EXPIRED_NO_RIDER"]) {
      expect(canRevealRiderContact("sender", s)).toBe(false);
    }
  });
});

describe("rider photo stability", () => {
  const now = Date.parse("2026-12-28T12:00:00Z");
  const in15 = new Date(now + 15 * 60_000).toISOString();

  it("adopts the first URL and keeps it while valid", () => {
    const first = stablePhotoUrl(null, "https://x/1", in15, now);
    expect(first?.url).toBe("https://x/1");
    // Poll re-signs: same photo, new URL — keep the current one.
    expect(stablePhotoUrl(first, "https://x/2", in15, now)?.url)
      .toBe("https://x/1");
  });

  it("refreshes once the current URL is expiring", () => {
    const current = { url: "https://x/1", expiresAtMs: now + 10_000 };
    expect(stablePhotoUrl(current, "https://x/2", in15, now)?.url)
      .toBe("https://x/2");
  });

  it("no approved photo means initial fallback", () => {
    expect(stablePhotoUrl(null, null, null, now)).toBeNull();
    expect(stablePhotoUrl({ url: "https://x/1", expiresAtMs: null },
      undefined, undefined, now)).toBeNull();
    expect(riderInitial("kwame")).toBe("K");
    expect(riderInitial("  ")).toBe("R");
  });
});

describe("mock rider card api", () => {
  it("tracking carries photo/rating fields but never a phone", async () => {
    const api = createMockApi();
    const view = await api.getTracking("sample-token");
    expect(view.rider?.first_name).toBe("Kwame");
    expect(view.rider?.photo_url).toBeNull();
    expect(view.rider?.rating_count).toBeGreaterThan(0);
    expect(JSON.stringify(view)).not.toContain("phone");
  });

  it("reveal works only for an actively assigned order", async () => {
    const api = createMockApi();
    const orders = await api.listOrders();
    const active = orders.find((o) => o.status === "EN_ROUTE");
    const delivered = orders.find((o) => o.status === "DELIVERED");
    expect(active && delivered).toBeTruthy();
    const contact = await api.revealRiderContact(active!.id);
    expect(contact.rider_first_name).toBe("Kwame");
    expect(contact.phone_e164).toMatch(/^\+233/);
    await expect(api.revealRiderContact(delivered!.id))
      .rejects.toThrow(/once a rider is assigned/);
    await expect(api.revealRiderContact("no-such-order"))
      .rejects.toThrow(/not found/i);
  });
});
