import { describe, expect, it } from "vitest";
import {
  applicationError, branchError, filterMerchantOrders, merchantStatusNext,
  merchantSummary, merchantTab,
} from "../lib/merchant";
import { bottomNav } from "../lib/workspace";
import type { CourierOrderResponse } from "../api/types";

const order = (over: Partial<CourierOrderResponse>): CourierOrderResponse => ({
  id: "1", reference: "PD-AAA111", quote_id: "q", delivery_task_id: "t",
  status: "SEARCHING", payment_method: "COD_CASH", payment_state: "COD_DUE_ON_DELIVERY",
  delivery_fee_pesewas: 2000, cod_amount_pesewas: 5000, cod_fee_pesewas: 200,
  protection_selected: false, protection_fee_pesewas: 0,
  total_collectable_pesewas: 7200, currency: "GHS", leave_at_door: false,
  pin_sms_enqueued: true, pickup_code: null, delivery_pin: null,
  tracking_token: null, confirmed_at: "2026-12-27T00:00:00Z",
  created_at: "2026-12-27T00:00:00Z", ...over,
} as CourierOrderResponse);

describe("merchant workspace", () => {
  it("tabs fall back to overview", () => {
    expect(merchantTab("branches")).toBe("branches");
    expect(merchantTab("settlements")).toBe("overview");
    expect(merchantTab(null)).toBe("overview");
  });
  it("summary derives only from own orders; open COD excludes completed/prepaid", () => {
    const s = merchantSummary([
      order({}), order({ id: "2", status: "DELIVERED" }),
      order({ id: "3", status: "EN_ROUTE", payment_method: "MOMO_PREPAID", total_collectable_pesewas: 0 }),
    ]);
    expect(s).toMatchObject({ total: 3, pending: 1, active: 1, delivered: 1,
      openCodOrders: 1, openCodCollectablePesewas: 7200, deliveryFeesPesewas: 6000 });
  });
  it("filters by search + bucket", () => {
    const orders = [order({}), order({ id: "2", reference: "PD-BBB222", status: "DELIVERED" })];
    expect(filterMerchantOrders(orders, "bbb", "all")).toHaveLength(1);
    expect(filterMerchantOrders(orders, "", "completed")).toHaveLength(1);
    expect(filterMerchantOrders(orders, "zzz", "all")).toHaveLength(0);
  });
  it("status guidance never promises bulk/settlements", () => {
    for (const st of ["PENDING", "APPROVED", "REJECTED", "SUSPENDED"])
      expect(merchantStatusNext(st).toLowerCase()).not.toMatch(/bulk|settlement|invoice/);
  });
  it("application + branch validation mirrors backend minimums", () => {
    expect(applicationError({})).toMatch(/required/);
    expect(applicationError({ legal_name: "Ama Retail Ltd", display_name: "Ama Retail",
      business_type: "Retail", contact_phone: "0244000000", branch_name: "Osu shop",
      address_line_1: "Oxford Street", area: "Osu", city: "Accra",
      contact_email: "bad" })).toMatch(/email/);
    expect(applicationError({ legal_name: "Ama Retail Ltd", display_name: "Ama Retail",
      business_type: "Retail", contact_phone: "0244000000", branch_name: "Osu shop",
      address_line_1: "Oxford Street", area: "Osu", city: "Accra" })).toBeNull();
    expect(branchError({ name: "x" })).toMatch(/required/);
    expect(branchError({ name: "Labadi", address_line_1: "Beach Road", area: "Labadi", city: "Accra" })).toBeNull();
  });
  it("merchant bottom nav has five labelled sections", () => {
    const nav = bottomNav("merchant");
    expect(nav.map((n) => n.label)).toEqual(["Overview", "Deliveries", "Send", "Branches", "Profile"]);
  });
});
