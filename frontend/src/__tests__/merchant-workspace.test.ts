import { describe, expect, it } from "vitest";
import {
  applicationError, branchError, branchPickup, filterMerchantOrders,
  merchantStatusNext, merchantSummary, merchantTab, parseBulkLines,
  type MerchantBranch,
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
    expect(merchantTab("settlements")).toBe("settlements");
    expect(merchantTab("bulk")).toBe("bulk");
    expect(merchantTab("nope")).toBe("overview");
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

describe("bulk quote lines", () => {
  const pickup = { address_text: "12 Oxford Street", area: "Osu",
    city: "Accra", latitude: 5.556, longitude: -0.182 };
  const ctx = { senderName: "Accra Goods", senderPhone: "0241234567",
    pickup, attested: true };

  it("parses name/area/address/phone/COD, address may contain commas", () => {
    const r = parseBulkLines(
      "Kojo Boateng, Labadi, 4 Beach Road, near the school, 0207654321, 150.50\n" +
      "Ama Serwaa, Osu, Oxford Street, 0244000111, 0", ctx);
    expect(r.errors).toEqual([]);
    expect(r.lines).toEqual([1, 2]);
    expect(r.payloads[0].recipient_name).toBe("Kojo Boateng");
    expect(r.payloads[0].dropoff.address_text).toBe("4 Beach Road, near the school");
    expect(r.payloads[0].dropoff.area).toBe("Labadi");
    expect(r.payloads[0].recipient_phone).toBe("+233207654321");
    expect(r.payloads[0].cod_amount_pesewas).toBe(15050);
    expect(r.payloads[0].payment_method).toBe("COD_CASH");
    expect(r.payloads[0].package.prohibited_items_attested).toBe(true);
    expect(r.payloads[1].cod_amount_pesewas).toBe(0);
  });

  it("unknown area / bad amount / short line are per-line errors", () => {
    const r = parseBulkLines(
      "Kojo, Kumasi, Somewhere, 0207654321, 150\n" +
      "Ama, Osu, Oxford Street, 0244000111, -5\n" +
      "too, short", ctx);
    expect(r.payloads).toEqual([]);
    expect(r.errors.map((e) => e.line)).toEqual([1, 2, 3]);
    expect(r.errors[0].message).toMatch(/Unknown dropoff area/);
  });

  it("more than 20 lines is refused whole", () => {
    const text = Array.from({ length: 21 },
      () => "Kojo, Labadi, Beach Road, 0207654321, 10").join("\n");
    const r = parseBulkLines(text, ctx);
    expect(r.payloads).toEqual([]);
    expect(r.errors[0].message).toMatch(/At most 20/);
  });

  it("branch pickup uses saved coords, else area preset, else null", () => {
    const branch = { address_line_1: "1 High Street", area: "Labadi",
      city: "Accra", latitude: null, longitude: null } as MerchantBranch;
    expect(branchPickup(branch)).toMatchObject(
      { area: "Labadi", latitude: 5.564, longitude: -0.143 });
    expect(branchPickup({ ...branch, latitude: 5.6, longitude: -0.1 }))
      .toMatchObject({ latitude: 5.6, longitude: -0.1 });
    expect(branchPickup({ ...branch, area: "Kumasi" })).toBeNull();
    expect(branchPickup(undefined)).toBeNull();
  });
});
