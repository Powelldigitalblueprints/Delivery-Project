import { describe, expect, it } from "vitest";
import { checkZone, isInPilotZone } from "../lib/geofence";
import {
  isValidBooking, isValidGhanaPhone, isValidGhanaPost, validateBooking,
  type BookingDraft,
} from "../lib/validation";

describe("pilot geofence (Osu-Cantonments-Labadi-Airport)", () => {
  it("includes the four pilot areas", () => {
    expect(isInPilotZone({ latitude: 5.556, longitude: -0.182 })).toBe(true); // Osu
    expect(isInPilotZone({ latitude: 5.586, longitude: -0.177 })).toBe(true); // Cantonments
    expect(isInPilotZone({ latitude: 5.564, longitude: -0.143 })).toBe(true); // Labadi
    expect(isInPilotZone({ latitude: 5.603, longitude: -0.187 })).toBe(true); // Airport Res.
  });
  it("excludes outside Accra/Tema and flags mixed trips", () => {
    expect(isInPilotZone({ latitude: 5.669, longitude: 0.017 })).toBe(false); // Tema
    expect(isInPilotZone({ latitude: 5.683, longitude: -0.167 })).toBe(false); // Madina
    const z = checkZone({ latitude: 5.556, longitude: -0.182 },
      { latitude: 5.669, longitude: 0.017 });
    expect(z).toEqual({ pickupInZone: true, dropoffInZone: false, bothInZone: false });
  });
});

const valid: BookingDraft = {
  senderName: "Ama", senderPhone: "024 000 0000",
  recipientName: "Kofi", recipientPhone: "+233550000000",
  pickupArea: "Osu", pickupAddress: "Shop 4", pickupLandmark: "Near station",
  pickupLat: 5.556, pickupLng: -0.182,
  dropoffArea: "Labadi", dropoffAddress: "House 2", dropoffLandmark: "Near beach road",
  ghanaPostGps: "GA-123-4567", dropoffLat: 5.564, dropoffLng: -0.143,
  category: "PARCEL", description: "Shoes", weightKg: 1, sizeBand: "SMALL",
  declaredValuePesewas: 20000, protectionSelected: false, fragile: false,
  prohibitedAttested: true, paymentMethod: "COD_CASH",
  deliveryFeePayer: "RECIPIENT", codAmountPesewas: 15000,
};

describe("validation (mirrors backend CourierQuoteCreate)", () => {
  it("accepts a complete booking; phone/GhanaPost formats", () => {
    expect(isValidBooking(valid)).toBe(true);
    expect(isValidGhanaPhone("0240000000")).toBe(true);
    expect(isValidGhanaPhone("12345")).toBe(false);
    expect(isValidGhanaPost("")).toBe(true);
    expect(isValidGhanaPost("GA-123-4567")).toBe(true);
    expect(isValidGhanaPost("Accra123")).toBe(false);
  });
  it("requires prohibited-items attestation and landmarks", () => {
    const e = validateBooking({ ...valid, prohibitedAttested: false, dropoffLandmark: " " });
    expect(e.prohibitedAttested).toBeTruthy();
    expect(e.dropoffLandmark).toBeTruthy();
  });
  it("enforces COD caps and declared-value/protection rules", () => {
    expect(validateBooking({ ...valid, codAmountPesewas: 60000 }).codAmount).toMatch(/GH₵500/);
    expect(validateBooking({ ...valid, paymentMethod: "COD_MOMO", codAmountPesewas: 250000 }).codAmount).toMatch(/GH₵2,000/);
    expect(validateBooking({ ...valid, declaredValuePesewas: 60000 }).declaredValue).toMatch(/protection/);
    expect(validateBooking({ ...valid, declaredValuePesewas: 60000, protectionSelected: true }).declaredValue).toBeUndefined();
    expect(validateBooking({ ...valid, paymentMethod: "MOMO_PREPAID" }).codAmount).toBeTruthy();
    expect(validateBooking({ ...valid, weightKg: 20 }).weightKg).toBeTruthy();
  });
});
