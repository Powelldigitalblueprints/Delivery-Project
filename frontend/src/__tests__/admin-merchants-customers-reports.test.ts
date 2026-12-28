import { describe, expect, it } from "vitest";
import { createMockApi } from "../api/mock";

describe("mock admin merchants/customers/reports (SAMPLE)", () => {
  it("merchant review mirrors backend transitions", async () => {
    const api = createMockApi();
    const pending = await api.listAdminMerchants("PENDING");
    expect(pending).toHaveLength(1);
    // Reject without a reason is refused, like the backend 422.
    await expect(api.reviewMerchant(pending[0].id, "reject", null))
      .rejects.toMatchObject({ status: 422 });
    const approved = await api.reviewMerchant(pending[0].id, "approve", null);
    expect(approved.status).toBe("APPROVED");
    expect(approved.reviewed_by).toBe("sample-admin");
    const suspended = await api.reviewMerchant(
      pending[0].id, "suspend", "Repeated late handovers");
    expect(suspended.status).toBe("SUSPENDED");
    // Suspended merchants can be re-approved; rejected is terminal here.
    expect((await api.reviewMerchant(pending[0].id, "approve", null)).status)
      .toBe("APPROVED");
    await expect(api.reviewMerchant(pending[0].id, "reject", "no"))
      .rejects.toMatchObject({ status: 409 });
  });

  it("customer search matches name/phone and honours limit", async () => {
    const api = createMockApi();
    const all = await api.listAdminCustomers();
    expect(all.length).toBeGreaterThanOrEqual(3);
    expect(all.some((c) => c.order_count === 0
      && c.last_order_at === null)).toBe(true);
    const byName = await api.listAdminCustomers("serwaa");
    expect(byName.map((c) => c.first_name)).toEqual(["Ama"]);
    expect(await api.listAdminCustomers("nobody")).toEqual([]);
    expect(await api.listAdminCustomers(undefined, 1)).toHaveLength(1);
  });

  it("report summary is internally consistent", async () => {
    const api = createMockApi();
    const report = await api.getAdminReport();
    const sum = (rows: Record<string, number>) =>
      Object.values(rows).reduce((s, n) => s + n, 0);
    expect(sum(report.orders_by_status)).toBe(report.orders_total);
    expect(sum(report.orders_by_payment_state)).toBe(report.orders_total);
    expect(report.delivered_count).toBe(report.orders_by_status.DELIVERED);
    expect(report.cod_outstanding_pesewas).toBe(
      report.cod_collected_goods_pesewas - report.cod_remitted_pesewas);
    expect(sum(report.merchants_by_status))
      .toBe((await api.listAdminMerchants()).length);
    expect(sum(report.riders_by_status))
      .toBe((await api.listAdminRiders()).length);
    expect(report.customers_count).toBeGreaterThan(0);
  });
});
