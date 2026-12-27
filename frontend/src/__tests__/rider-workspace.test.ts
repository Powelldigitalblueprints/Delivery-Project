import { describe, expect, it } from "vitest";
import { riderNextAction, riderTabFromSearch } from "../lib/riderWorkspace";
import { bottomNav } from "../lib/workspace";

const base = { online: true, hasOffer: false, jobStatus: null,
  approved: true, hasVehicle: true, stale: false };
describe("rider workspace (Phase 3)", () => {
  it("tabs parse from search, default dashboard", () => {
    expect(riderTabFromSearch("?tab=earnings")).toBe("earnings");
    expect(riderTabFromSearch("?tab=nope")).toBe("dashboard");
    expect(riderTabFromSearch("")).toBe("dashboard");
  });
  it("next action follows job state first", () => {
    expect(riderNextAction({ ...base, jobStatus: "ASSIGNED" })).toMatch(/pickup/i);
    expect(riderNextAction({ ...base, jobStatus: "ARRIVING_DROPOFF" })).toMatch(/PIN/);
    expect(riderNextAction({ ...base, hasOffer: true })).toMatch(/offer/i);
    expect(riderNextAction({ ...base, online: false })).toMatch(/online/i);
    expect(riderNextAction({ ...base, stale: true })).toMatch(/location/i);
    expect(riderNextAction(base)).toMatch(/waiting/i);
  });
  it("rider bottom nav is the five rider sections", () => {
    expect(bottomNav("rider").map((i) => i.label))
      .toEqual(["Dashboard", "Offers", "Active", "Earnings", "Profile"]);
  });
});
