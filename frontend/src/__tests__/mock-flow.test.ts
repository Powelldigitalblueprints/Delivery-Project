import { describe, expect, it } from "vitest";
import { createMockApi, MOCK_OTP } from "../api/mock";
import type { CourierQuoteCreate } from "../api/types";

const payload: CourierQuoteCreate = {
  sender_name: "Ama", sender_phone: "+233240000000",
  recipient_name: "Kofi", recipient_phone: "+233550000000",
  pickup: { address_text: "Shop 4", area: "Osu", city: "Accra",
    landmark: "Near station", ghana_post_gps: null, latitude: 5.556, longitude: -0.182 },
  dropoff: { address_text: "House 2", area: "Labadi", city: "Accra",
    landmark: "Near beach road", ghana_post_gps: "GA-123-4567",
    latitude: 5.564, longitude: -0.143 },
  package: { category: "PARCEL", description: "Shoes", weight_kg: 1,
    size_band: "SMALL", declared_value_pesewas: 20000, fragile: false,
    prohibited_items_attested: true, attestation_version: "v1" },
  payment_method: "COD_CASH", delivery_fee_payer: "RECIPIENT",
  cod_amount_pesewas: 15000, declared_value_protection: false,
  leave_at_door: false, leave_at_door_instruction: null,
};

describe("mock flow: OTP -> quote -> confirm -> tracking", () => {
  it("rejects wrong OTP, accepts the sample OTP", async () => {
    const api = createMockApi();
    await expect(api.verifyPhone("+233240000000", "000000")).rejects.toThrow(/123456/);
    await expect(api.verifyPhone("+233240000000", MOCK_OTP)).resolves.toBeTruthy();
  });
  it("quotes with real math and confirms with PIN + tracking shown once", async () => {
    const api = createMockApi();
    const quote = await api.createQuote(payload);
    expect(quote.delivery_fee_pesewas).toBeGreaterThanOrEqual(1600);
    expect(quote.cod_fee_pesewas).toBe(200);
    expect(quote.total_collectable_pesewas)
      .toBe(15000 + quote.delivery_fee_pesewas + 200);
    const order = await api.confirmOrder(quote.id, "test-key");
    expect(order.delivery_pin).toMatch(/^\d{4}$/);
    expect(order.pickup_code).toMatch(/^\d{4}$/);
    expect(order.tracking_url).toMatch(/^\/t\//);
    const listed = await api.listOrders();
    expect(listed[0].reference).toBe(order.reference);
    const tracking = await api.getTracking(order.tracking_token!);
    expect(tracking.timeline.length).toBeGreaterThan(0);
    await expect(api.getTracking("expired")).rejects.toThrow(/expired/);
  });
  it("rider goes online, gets a 25s offer, accepts", async () => {
    const api = createMockApi();
    await api.setAvailability(true);
    const offers = await api.listOffers();
    expect(offers).toHaveLength(1);
    const ttl = new Date(offers[0].expires_at).getTime()
      - new Date(offers[0].offered_at).getTime();
    expect(ttl).toBe(25000);
    const accepted = await api.respondToOffer(offers[0].id, true);
    expect(accepted.status).toBe("ACCEPTED");
    expect(await api.listOffers()).toHaveLength(0);
  });
});
