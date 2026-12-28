import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  parseGhsAmount, sameLocationWarning, validateBooking, validateDetailsStep,
  type BookingDraft,
} from "../lib/validation";
import {
  classifyOrder, findReturnOrder, parseReturnParams,
} from "../lib/paymentReturn";
import type { CourierOrderResponse } from "../api/types";

const empty: BookingDraft = {
  senderName: "", senderPhone: "", recipientName: "", recipientPhone: "",
  pickupArea: "Osu", pickupAddress: "", pickupLandmark: "",
  pickupLat: 5.556, pickupLng: -0.182,
  dropoffArea: "Labadi", dropoffAddress: "", dropoffLandmark: "",
  ghanaPostGps: "", dropoffLat: 5.564, dropoffLng: -0.143,
  category: "PARCEL", description: "", weightKg: 1, sizeBand: "SMALL",
  declaredValuePesewas: 0, protectionSelected: false, fragile: false,
  prohibitedAttested: false, paymentMethod: "COD_CASH",
  deliveryFeePayer: "RECIPIENT", codAmountPesewas: 0,
};
const valid: BookingDraft = {
  ...empty, senderName: "Ama", senderPhone: "024 000 0000",
  recipientName: "Kofi", recipientPhone: "055 000 0000",
  pickupAddress: "Shop 4", pickupLandmark: "Near station",
  dropoffAddress: "House 2", dropoffLandmark: "Near beach road",
  description: "Shoes", prohibitedAttested: true, codAmountPesewas: 15000,
};

describe("P1 booking step-1 gate", () => {
  it("empty details produce inline errors for every required field", () => {
    const e = validateDetailsStep(empty);
    for (const k of ["senderName", "senderPhone", "recipientName",
      "recipientPhone", "pickupAddress", "pickupLandmark", "dropoffAddress",
      "dropoffLandmark", "description", "prohibitedAttested"])
      expect(e[k], k).toBeTruthy();
    expect(e.codAmount).toBeUndefined(); // goods amount lives on screen 2
  });
  it("complete details pass; bad Ghana phones and weight are caught", () => {
    expect(validateDetailsStep(valid)).toEqual({});
    expect(validateDetailsStep({ ...valid, senderPhone: "12345" }).senderPhone).toBeTruthy();
    expect(validateDetailsStep({ ...valid, recipientPhone: "+233123" }).recipientPhone).toBeTruthy();
    expect(validateDetailsStep({ ...valid, weightKg: 0 }).weightKg).toBeTruthy();
    expect(validateDetailsStep({ ...valid, weightKg: 16 }).weightKg).toBeTruthy();
  });
  it("BookPage advance is gated on validateDetailsStep", () => {
    const src = readFileSync(new URL("../pages/BookPage.tsx", import.meta.url), "utf8");
    expect(src).toContain("validateDetailsStep(d)");
    expect(src).not.toContain("function goStep(next: number) { setStep(next); }");
  });
});

describe("P1 goods/declared amounts", () => {
  it("GH₵10,000 cash goods exceeds the GH₵500 cap", () => {
    const { pesewas, error } = parseGhsAmount("10000");
    expect(error).toBeNull();
    expect(validateBooking({ ...valid, codAmountPesewas: pesewas }).codAmount)
      .toMatch(/GH₵500/);
    expect(validateBooking({ ...valid, paymentMethod: "COD_MOMO",
      codAmountPesewas: pesewas }).codAmount).toMatch(/GH₵2,000/);
  });
  it("-50 is an explicit error, never silently GH₵0", () => {
    expect(parseGhsAmount("-50").error).toMatch(/negative/i);
    expect(parseGhsAmount("-0.01").error).toMatch(/negative/i);
    expect(parseGhsAmount("abc").error).toBeTruthy();
    expect(parseGhsAmount("")).toEqual({ pesewas: 0, error: null });
    expect(parseGhsAmount("150.50")).toEqual({ pesewas: 15050, error: null });
    expect(validateBooking({ ...valid, codAmountPesewas: -5000 }).codAmount)
      .toMatch(/negative/i);
    expect(validateBooking({ ...valid, declaredValuePesewas: -1 }).declaredValue)
      .toMatch(/negative/i);
  });
});

describe("P1 same pickup/dropoff warning", () => {
  it("warns on identical pins or identical area+address, not otherwise", () => {
    expect(sameLocationWarning(valid)).toBeNull();
    expect(sameLocationWarning({ ...valid,
      dropoffLat: valid.pickupLat, dropoffLng: valid.pickupLng })).toMatch(/same place/);
    expect(sameLocationWarning({ ...valid, dropoffArea: "Osu",
      dropoffAddress: " shop 4 " })).toMatch(/same place/);
  });
});

describe("P1 radio/checkbox CSS", () => {
  it("brand.css pins checkbox/radio to 1.25rem with no min-height", () => {
    const css = readFileSync(new URL("../brand.css", import.meta.url), "utf8");
    const block = css.slice(css.indexOf('input[type="checkbox"]'));
    expect(block).toContain("width: 1.25rem");
    expect(block).toContain("min-height: 0");
    expect(block).toContain("accent-color");
  });
});

const order = (over: Partial<CourierOrderResponse>): CourierOrderResponse => ({
  id: "o1", reference: "YP-AAA", quote_id: "q1", delivery_task_id: "t1",
  status: "DRAFT_QUOTE", payment_method: "MOMO_PREPAID",
  payment_state: "AWAITING_PREPAYMENT", delivery_fee_pesewas: 1600,
  cod_amount_pesewas: 0, cod_fee_pesewas: 0, protection_selected: false,
  protection_fee_pesewas: 0, total_collectable_pesewas: 0, currency: "GHS",
  leave_at_door: false, pin_sms_enqueued: false, pickup_code: null,
  delivery_pin: null, tracking_token: null, tracking_url: null,
  confirmed_at: "2026-12-28T00:00:00Z", created_at: "2026-12-28T00:00:00Z",
  ...over,
} as CourierOrderResponse);

describe("P1 payment return", () => {
  it("parses Bachs return params as hints only", () => {
    expect(parseReturnParams(new URLSearchParams("order_id=o1&status=success")))
      .toEqual({ orderId: "o1", reference: null, providerOutcome: "success" });
    expect(parseReturnParams(new URLSearchParams("reference=YP-AAA&status=cancelled"))
      .providerOutcome).toBe("cancelled");
    expect(parseReturnParams(new URLSearchParams("")))
      .toEqual({ orderId: null, reference: null, providerOutcome: null });
  });
  it("backend payment_state is authoritative over provider claims", () => {
    expect(classifyOrder(order({ payment_state: "PAID" }), "cancelled")).toBe("paid");
    expect(classifyOrder(order({}), "success")).toBe("pending"); // webhook not yet in
    expect(classifyOrder(order({}), "cancelled")).toBe("failed");
    expect(classifyOrder(order({ status: "CANCELLED_BY_SENDER" }))).toBe("failed");
    expect(classifyOrder(null)).toBe("unknown");
  });
  it("finds the returning order by id, reference, or latest unpaid prepaid", () => {
    const orders = [order({}), order({ id: "o2", reference: "YP-BBB",
      payment_state: "PAID", created_at: "2026-12-28T01:00:00Z" })];
    expect(findReturnOrder(orders, { orderId: "o2", reference: null })?.id).toBe("o2");
    expect(findReturnOrder(orders, { orderId: null, reference: "YP-AAA" })?.id).toBe("o1");
    expect(findReturnOrder(orders, { orderId: "nope", reference: null })).toBeNull();
    expect(findReturnOrder(orders, { orderId: null, reference: null })?.id).toBe("o1");
  });
  it("route is registered and retry uses the existing intent API", () => {
    const app = readFileSync(new URL("../App.tsx", import.meta.url), "utf8");
    expect(app).toContain('path="/book/payment-return"');
    const page = readFileSync(
      new URL("../pages/PaymentReturnPage.tsx", import.meta.url), "utf8");
    expect(page).toContain("createPrepaidIntent");
    expect(page).toContain('to="/orders"');
    const book = readFileSync(new URL("../pages/BookPage.tsx", import.meta.url), "utf8");
    expect(book).toContain("savePendingPayment");
  });
});
