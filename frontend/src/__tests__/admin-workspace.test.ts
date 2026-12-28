import { describe, expect, it } from "vitest";
import { adminTabFromSearch, filterBoard, filterRiders, filterTasks,
  overviewKpis, paginate } from "../lib/adminWorkspace";
import { bottomNav } from "../lib/workspace";
import type { AdminBoard } from "../lib/admin";

const now = Date.parse("2026-12-27T10:00:00Z");
const board: AdminBoard = {
  generatedAt: "2026-12-27T10:00:00Z",
  riders: [
    { riderId: "r1", name: "Ama", status: "APPROVED", isOnline: true,
      latitude: 5.6, longitude: -0.2, lastLocationAt: "2026-12-27T09:59:30Z",
      activeTaskReference: null, codOutstandingPesewas: 0, codCapPesewas: 100000, documents: [] },
    { riderId: "r2", name: "Kofi", status: "APPROVED", isOnline: true,
      latitude: 5.6, longitude: -0.2, lastLocationAt: "2026-12-27T09:59:30Z",
      activeTaskReference: "PD-2", codOutstandingPesewas: 5000, codCapPesewas: 100000, documents: [] },
  ],
  tasks: [
    { taskId: "t1", orderId: "o1", reference: "PD-1", status: "SEARCHING",
      riderId: null, riderName: null, pickupArea: "Osu", dropoffArea: "Labadi",
      pickup: { latitude: 5.55, longitude: -0.18 }, dropoff: { latitude: 5.56, longitude: -0.17 },
      paymentMethod: "COD_CASH", codAmountPesewas: 5000, deliveryFeePesewas: 1800,
      declaredValuePesewas: 5000, protectionSelected: false,
      createdAt: "2026-12-27T09:55:00Z", updatedAt: "2026-12-27T09:55:00Z", timeline: [] },
    { taskId: "t2", orderId: "o2", reference: "PD-2", status: "EN_ROUTE",
      riderId: "r2", riderName: "Kofi", pickupArea: "Teshie", dropoffArea: "Nungua",
      pickup: { latitude: 5.58, longitude: -0.1 }, dropoff: { latitude: 5.6, longitude: -0.08 },
      paymentMethod: "MOMO_PREPAID", codAmountPesewas: 0, deliveryFeePesewas: 1600,
      declaredValuePesewas: 5000, protectionSelected: false,
      createdAt: "2026-12-27T09:40:00Z", updatedAt: "2026-12-27T09:58:00Z", timeline: [] },
  ],
  offers: [{ offerId: "f1", taskId: "t1", reference: "PD-1", riderName: "Ama",
    status: "OFFERED", ringM: 2000, offeredAt: "2026-12-27T09:59:50Z",
    expiresAt: "2026-12-27T10:00:15Z", distanceToPickupM: 900 }],
};
describe("admin workspace (Phase 4)", () => {
  it("tabs parse, legacy aliases map, default overview", () => {
    expect(adminTabFromSearch("?tab=finance")).toBe("finance");
    expect(adminTabFromSearch("?tab=merchants")).toBe("merchants");
    expect(adminTabFromSearch("?tab=customers")).toBe("customers");
    expect(adminTabFromSearch("?tab=reports")).toBe("reports");
    expect(adminTabFromSearch("?tab=board")).toBe("live");
    expect(adminTabFromSearch("?tab=tasks")).toBe("deliveries");
    expect(adminTabFromSearch("?tab=nope")).toBe("overview");
  });
  it("overview KPIs derive only from payloads", () => {
    const k = overviewKpis(board,
      [{ status: "SUBMITTED" }, { status: "PAID" }],
      [{ status: "FAILED" }, { status: "CAPTURED" }],
      [{ method: "CASH", outstanding_pesewas: 5000, rider_id: "r2",
        remit_due_at: "2026-12-26T22:00:00Z" }], now);
    expect(k).toMatchObject({ activeDeliveries: 2, unassigned: 1, searching: 1,
      availableRiders: 1, busyRiders: 1, openClaims: 1, paymentIssues: 1,
      codOutstandingPesewas: 5000, codOverdue: 1, liveOffers: 1 });
  });
  it("deliveries search/filter + pagination", () => {
    expect(filterTasks(board.tasks, { query: "teshie", status: "ALL", payment: "ALL" })
      .map((t) => t.reference)).toEqual(["PD-2"]);
    expect(filterTasks(board.tasks, { query: "", status: "SEARCHING", payment: "COD_CASH" }))
      .toHaveLength(1);
    expect(paginate([1, 2, 3], 9, 2)).toEqual({ page: 2, pages: 2, rows: [3] });
  });
  it("live map + rider filters", () => {
    const f = filterBoard(board, { status: "EN_ROUTE", riderId: "r2", onlineOnly: true });
    expect(f.tasks.map((t) => t.reference)).toEqual(["PD-2"]);
    expect(f.riders.map((r) => r.name)).toEqual(["Kofi"]);
    expect(filterRiders([{ first_name: "Ama", last_name: "S", status: "APPROVED" }],
      "ama", "ALL")).toHaveLength(1);
  });
  it("admin bottom nav is brief sections", () => {
    expect(bottomNav("admin").map((i) => i.label))
      .toEqual(["Overview", "Live", "Deliveries", "Riders", "Finance"]);
  });
});
