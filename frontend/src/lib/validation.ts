import { haversineM, PRICING, type PaymentMethod } from "./pricing";

/** Ghana mobile: 0XX XXX XXXX or +233 XX XXX XXXX (backend normalises to E.164). */
export function isValidGhanaPhone(raw: string): boolean {
  const digits = raw.replace(/[\s-]/g, "");
  return /^(\+233|0)[235]\d{8}$/.test(digits);
}
export const normalizeGhanaPhone = (raw: string): string => {
  const digits = raw.replace(/[\s-]/g, "");
  return digits.startsWith("0") ? `+233${digits.slice(1)}` : digits;
};

/** Backend pattern: ^[A-Z]{2}-\d{3,4}-\d{4}$ e.g. GA-123-4567. Optional field. */
export const isValidGhanaPost = (raw: string): boolean =>
  raw.trim() === "" || /^[A-Z]{2}-\d{3,4}-\d{4}$/.test(raw.trim().toUpperCase());

export const isValidOtp = (raw: string): boolean => /^\d{6}$/.test(raw.trim());
export const isValidPin = (raw: string): boolean => /^\d{4}$/.test(raw.trim());

export interface BookingDraft {
  senderName: string; senderPhone: string;
  recipientName: string; recipientPhone: string;
  pickupArea: string; pickupAddress: string; pickupLandmark: string;
  pickupLat: number; pickupLng: number;
  dropoffArea: string; dropoffAddress: string; dropoffLandmark: string;
  ghanaPostGps: string; dropoffLat: number; dropoffLng: number;
  category: string; description: string; weightKg: number; sizeBand: string;
  declaredValuePesewas: number; protectionSelected: boolean; fragile: boolean;
  prohibitedAttested: boolean;
  paymentMethod: PaymentMethod; deliveryFeePayer: "SENDER" | "RECIPIENT";
  codAmountPesewas: number;
}

/** Returns field -> message. Mirrors backend CourierQuoteCreate rules. */
export function validateBooking(d: BookingDraft): Record<string, string> {
  const e: Record<string, string> = {};
  if (!d.senderName.trim()) e.senderName = "Enter your name.";
  if (!isValidGhanaPhone(d.senderPhone)) e.senderPhone = "Enter a valid Ghana mobile number.";
  if (!d.recipientName.trim()) e.recipientName = "Enter the recipient's name.";
  if (!isValidGhanaPhone(d.recipientPhone)) e.recipientPhone = "Enter the recipient's Ghana mobile number.";
  if (!d.pickupAddress.trim()) e.pickupAddress = "Describe the pickup place.";
  if (!d.pickupLandmark.trim()) e.pickupLandmark = "Add a nearby landmark — riders navigate by landmark.";
  if (!d.dropoffAddress.trim()) e.dropoffAddress = "Describe the delivery place.";
  if (!d.dropoffLandmark.trim()) e.dropoffLandmark = "Add a nearby landmark — riders navigate by landmark.";
  if (!isValidGhanaPost(d.ghanaPostGps)) e.ghanaPostGps = "GhanaPost code must look like GA-123-4567.";
  if (!d.description.trim()) e.description = "Say what is in the parcel.";
  if (!(d.weightKg > 0 && d.weightKg <= 15)) e.weightKg = "Motorcycle limit is 15 kg.";
  if (!d.prohibitedAttested) e.prohibitedAttested = "You must confirm no prohibited items.";
  if (d.declaredValuePesewas < 0)
    e.declaredValue = "Declared value cannot be negative.";
  if (d.codAmountPesewas < 0)
    e.codAmount = "Goods amount cannot be negative.";
  const declaredCap = d.protectionSelected
    ? PRICING.protectedMaxDeclaredPesewas : PRICING.maxDeclaredPesewas;
  if (d.declaredValuePesewas > declaredCap)
    e.declaredValue = d.protectionSelected
      ? "Declared value cannot exceed GH₵2,000 even with protection."
      : "Declared value over GH₵500 needs protection (covers up to GH₵2,000).";
  if (!e.declaredValue && d.protectionSelected && d.declaredValuePesewas <= 0)
    e.declaredValue = "Protection needs a declared value above GH₵0.";
  if (d.paymentMethod === "MOMO_PREPAID" && d.codAmountPesewas > 0)
    e.codAmount = "Prepaid orders cannot carry a COD amount.";
  if (d.paymentMethod === "COD_CASH" && d.codAmountPesewas > PRICING.codCashMaxPesewas)
    e.codAmount = "Cash on delivery is capped at GH₵500 per order. Use COD MoMo for more.";
  if (d.paymentMethod === "COD_MOMO" && d.codAmountPesewas > PRICING.codMomoMaxPesewas)
    e.codAmount = "COD MoMo is capped at GH₵2,000 per order.";
  if (!e.codAmount && d.paymentMethod !== "MOMO_PREPAID" && d.codAmountPesewas <= 0)
    e.codAmount = "Enter the amount the recipient will pay for the goods.";
  return e;
}
export const isValidBooking = (d: BookingDraft): boolean =>
  Object.keys(validateBooking(d)).length === 0;

/** Earliest booking step (0 Pickup, 1 Dropoff, 2 Package, 3 Quote) holding an error. */
export function bookingErrorStep(errors: Record<string, string>): number {
  const stepOf: Record<string, number> = {
    senderName: 0, senderPhone: 0, pickupAddress: 0, pickupLandmark: 0,
    recipientName: 1, recipientPhone: 1, dropoffAddress: 1,
    dropoffLandmark: 1, ghanaPostGps: 1,
    description: 2, weightKg: 2, declaredValue: 2, prohibitedAttested: 2,
    codAmount: 3,
  };
  const steps = Object.keys(errors).map((k) => stepOf[k] ?? 3);
  return steps.length ? Math.min(...steps) : 3;
}

/**
 * Parse a raw GH₵ amount typed by the user. Unlike pesewasFromGhs (which
 * silently maps anything unparseable to 0), this reports negatives and
 * malformed input so "-50" can never slip through as GH₵0.
 * Empty input is GH₵0 with no error (required-ness is checked separately).
 */
export function parseGhsAmount(raw: string): { pesewas: number; error: string | null } {
  const cleaned = raw.trim().replace(/,/g, "");
  if (cleaned === "") return { pesewas: 0, error: null };
  if (/^-/.test(cleaned))
    return { pesewas: 0, error: "Amount cannot be negative. Enter GH₵0 or more." };
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned))
    return { pesewas: 0, error: "Enter an amount like 150 or 150.50." };
  return { pesewas: Math.round(Number.parseFloat(cleaned) * 100), error: null };
}

/** Step-0 (Delivery details) errors only — everything except the goods
 *  amount, which is chosen on the Quote & pay screen. Used to block
 *  advancing from an incomplete first screen. */
export function validateDetailsStep(d: BookingDraft): Record<string, string> {
  const { codAmount: _cod, ...rest } = validateBooking(d);
  return rest;
}

/** Non-blocking warning when pickup and dropoff look like the same place
 *  (pins within 100 m, or identical area + address text). */
export function sameLocationWarning(d: BookingDraft): string | null {
  const metres = haversineM(
    { latitude: d.pickupLat, longitude: d.pickupLng },
    { latitude: d.dropoffLat, longitude: d.dropoffLng });
  const norm = (v: string) => v.trim().toLowerCase().replace(/\s+/g, " ");
  const sameText = norm(d.pickupAddress) !== "" &&
    norm(d.pickupAddress) === norm(d.dropoffAddress) &&
    norm(d.pickupArea) === norm(d.dropoffArea);
  if (metres <= 100 || sameText)
    return "Pickup and dropoff look like the same place. Check the pins and addresses before you continue.";
  return null;
}
