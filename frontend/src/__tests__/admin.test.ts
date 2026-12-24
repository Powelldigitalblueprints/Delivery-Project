import { describe, expect, it } from "vitest";
import { createMockApi } from "../api/mock";
import {
  adminAccessState, claimEntitlement, codSummary, deriveAlerts,
  dispatchStats, forceableTargets, pricingConfigRows,
  reassignNeedsCustodyNote, validateClaimApprove,
} from "../lib/admin";

describe("admin rules (slice 8 / D4 / D5 / D9 mirrors)", () => {
  it("force edges exhaustive, proof edges never forceable", () => {
    expect(forceableTargets("SEARCHING")).toEqual(
      ["ASSIGNED", "EXPIRED_NO_RIDER", "CANCELLED_BY_SYSTEM"]);
    expect(forceableTargets("ARRIVING_DROPOFF")).toEqual(
      ["UNABLE_TO_DELIVER", "CANCELLED_BY_SYSTEM"]);
    expect(forceableTargets("DELIVERED")).toEqual([]);
    for (const s of ["ASSIGNED", "PICKED_UP", "EN_ROUTE"])
      expect(forceableTargets(s)).not.toContain("DELIVERED");
    expect(reassignNeedsCustodyNote("EN_ROUTE")).toBe(true);
    expect(reassignNeedsCustodyNote("ASSIGNED")).toBe(false);
  });
  it("claim entitlement caps goods at cover + full fee (D4)", () => {
    const c = { claimed_amount_pesewas: 38000, cover_cap_pesewas: 25000,
      delivery_fee_pesewas: 2200 };
    expect(claimEntitlement(c)).toEqual({ goodsPesewas: 25000,
      feeRefundPesewas: 2200, totalPesewas: 27200 });
    expect(validateClaimApprove(c, 26000, null)).toMatch(/cover/);
    expect(validateClaimApprove(c, 0, 0)).toMatch(/positive/);
    expect(validateClaimApprove(c, null, null)).toBeNull();
  });
  it("pricing config rows carry aggressive fare set", () => {
    const rows = pricingConfigRows();
    expect(rows[0]).toContain("GH₵10.00");
    expect(rows.some((r) => r.join(" ").includes("GH₵1,000"))).toBe(true);
  });
  it("pricing rows render live config values", async () => {
    const api = createMockApi();
    const rows = pricingConfigRows(await api.getPricingConfig());
    expect(rows[0]).toEqual(["Pricing version", "aggressive-v1",
      "snapshotted per quote"]);
    expect(rows.some(([k, v]) => k === "COD cash" && v.includes("GH₵500.00")))
      .toBe(true);
    const me = await api.me();
    expect(me.permissions).toContain("deliveries.ops");
  });
  it("access state: mock sample, 403 denied", () => {
    expect(adminAccessState("mock", null)).toBe("sample");
    expect(adminAccessState("live", 403)).toBe("denied");
    expect(adminAccessState("live", null)).toBe("checking");
  });
});

describe("mock admin cockpit (SAMPLE)", () => {
  it("board alerts: stale rider, searching, stuck, cash cap", async () => {
    const api = createMockApi();
    const board = await api.getBoard();
    const alerts = deriveAlerts(board, Date.now());
    const kinds = alerts.map((a) => a.kind);
    expect(kinds).toContain("STALE_RIDER");
    expect(kinds).toContain("NO_RIDER");
    expect(kinds).toContain("STUCK_TASK");
    expect(kinds).toContain("CASH_CAP_NEAR");
    const stats = dispatchStats(board, Date.now());
    expect(stats.onlineRiders).toBe(2);
    expect(stats.searching).toBe(1);
    expect(stats.expiredOffers).toBe(1);
  });
  it("rider review + suspend effects + reason guards", async () => {
    const api = createMockApi();
    const pending = await api.listAdminRiders("PENDING");
    expect(pending).toHaveLength(1);
    await expect(api.reviewRider(pending[0].id, "reject", null))
      .rejects.toThrow(/reason/);
    const approved = await api.reviewRider(pending[0].id, "approve", null);
    expect(approved.status).toBe("APPROVED");
    const suspended = await api.reviewRider(approved.id, "suspend",
      "SAMPLE misconduct");
    expect(suspended.status).toBe("SUSPENDED");
    expect(suspended.suspension_effects).toMatchObject({ set_offline: true });
  });
  it("unlock, without-pin disposition one-shot, force + reassign", async () => {
    const api = createMockApi();
    const locked = await api.listLockedCodes();
    expect(locked[0].delivery_pin_attempts).toBe(5);
    const un = await api.unlockCode(locked[0].order_id, "DELIVERY_PIN",
      "verified recipient by phone");
    expect(un.unlocked).toBe(true);
    await expect(api.unlockCode(locked[0].order_id, "DELIVERY_PIN", "again"))
      .rejects.toMatchObject({ code: "CODE_NOT_LOCKED" });
    const wp = await api.listWithoutPin(false);
    const d = await api.dispositionWithoutPin(wp[0].task_id, "ACCEPTED",
      "photo + security log checked");
    expect(d.disposition).toBe("ACCEPTED");
    await expect(api.dispositionWithoutPin(wp[0].task_id, "ESCALATED", "x"))
      .rejects.toThrow(/Already/);
    const board = await api.getBoard();
    const searching = board.tasks.find((t) => t.status === "SEARCHING")!;
    const forced = await api.forceTransition(searching.taskId, "ASSIGNED",
      "idle rider nearby", "rider-yaw");
    expect(forced.status).toBe("ASSIGNED");
    const re = await api.reassign(searching.taskId, "rider-kwame",
      "closer to pickup", null);
    expect(re.assigned_rider_id).toBe("rider-kwame");
  });
  it("claims lifecycle + reconciliation + payout/refund + audit", async () => {
    const api = createMockApi();
    const [claim] = await api.listClaims("SUBMITTED");
    expect(claim.cover_cap_pesewas).toBe(25000);
    await api.claimAction(claim.id, "start-review", {});
    const approved = await api.claimAction(claim.id, "approve", {});
    expect(approved.approved_total_pesewas).toBe(27200);
    const paid = await api.claimAction(claim.id, "pay",
      { payout_method: "MOMO", payout_reference: "SAMPLE-REF" });
    expect(paid.status).toBe("PAID");
    const recon = await api.getReconciliation();
    expect(recon.ledger_balanced).toBe(true);
    expect(recon.overdue_cod_collections.length).toBe(1);
    const cod = codSummary(await api.listCodCollections(), Date.now());
    expect(cod.outstandingPesewas).toBe(78500);
    expect(cod.overdueCount).toBe(1);
    const batch = await api.createPayoutBatch(null);
    expect(batch.status).toBe("PAID");
    const refund = await api.createRefund("order-1", 1920, "SAMPLE failure");
    expect(refund.status).toBe("PROCESSED");
    const audit = await api.listAudit();
    expect(audit.some((a) => a.action === "CLAIM_PAY")).toBe(true);
    expect((await api.listContactReveals())[0].revealed_fields)
      .toContain("recipient_phone");
  });
});
