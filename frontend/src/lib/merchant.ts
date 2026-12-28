/** Merchant workspace helpers. Backend contracts: GET/POST/PATCH
 *  /merchants/me(+branches), own courier orders, GET
 *  /merchants/me/settlements + /invoices (derived rows), and POST
 *  /merchants/me/bulk-quotes (approved merchants, quotes only). */
import { bucketCounts, orderBucket } from "./customer";
import { PRESET_PLACES } from "./geofence";
import { normalizeGhanaPhone, parseGhsAmount } from "./validation";
import type { CourierOrderResponse, CourierQuoteCreate } from "../api/types";

export interface MerchantProfile {
  id: string; owner_user_id: string; legal_name: string; display_name: string;
  business_type: string; registration_number: string | null;
  tax_identification_number: string | null; contact_email: string | null;
  contact_phone_e164: string; description: string | null; status: string;
  rejection_reason: string | null; reviewed_at: string | null;
  created_at: string; updated_at: string;
}
export interface MerchantBranch {
  id: string; merchant_id: string; name: string;
  contact_phone_e164: string | null; address_line_1: string;
  address_line_2: string | null; area: string; city: string; region: string;
  country_code: string; latitude: number | null; longitude: number | null;
  place_id: string | null; opening_hours_note: string | null;
  is_active: boolean; created_at: string; updated_at: string;
}
export interface MerchantApplication {
  legal_name: string; display_name: string; business_type: string;
  registration_number?: string | null; contact_email?: string | null;
  contact_phone: string; description?: string | null;
  branch_name: string; address_line_1: string; area: string; city: string;
  region?: string; opening_hours_note?: string | null;
}
export interface BranchCreate {
  name: string; contact_phone?: string | null; address_line_1: string;
  area: string; city: string; region?: string;
  opening_hours_note?: string | null;
}
export interface MerchantUpdate {
  display_name?: string; contact_email?: string | null;
  contact_phone?: string; description?: string | null;
}

export const MERCHANT_TABS = ["overview", "deliveries", "settlements", "bulk",
  "branches", "profile"] as const;
export type MerchantTab = (typeof MERCHANT_TABS)[number];
export function merchantTab(raw: string | null): MerchantTab {
  return (MERCHANT_TABS as readonly string[]).includes(raw ?? "")
    ? (raw as MerchantTab) : "overview";
}

const STATUS_NEXT: Record<string, string> = {
  PENDING: "Application received — under review. You can still book single deliveries meanwhile.",
  UNDER_REVIEW: "Your application is being reviewed. You can still book single deliveries meanwhile.",
  APPROVED: "Approved merchant. Book single deliveries from any branch today.",
  REJECTED: "Application not approved. Check the reason below, update your details, or contact support.",
  SUSPENDED: "Merchant account suspended. Contact support before booking as a business.",
};
export function merchantStatusNext(status: string): string {
  return STATUS_NEXT[status] ?? "Book single deliveries while your merchant account is set up.";
}

/** KPIs derived only from the merchant's own order payloads. COD collectable
 *  is what recipients pay at the door on open COD orders — NOT a settlement
 *  balance (that comes from GET /merchants/me/settlements). */
export function merchantSummary(orders: CourierOrderResponse[]) {
  const counts = bucketCounts(orders);
  const openCod = orders.filter((o) =>
    orderBucket(o.status) !== "completed" && o.payment_method.startsWith("COD"));
  return {
    ...counts,
    total: orders.length,
    delivered: orders.filter((o) => o.status === "DELIVERED").length,
    openCodOrders: openCod.length,
    openCodCollectablePesewas: openCod.reduce((s, o) => s + o.total_collectable_pesewas, 0),
    deliveryFeesPesewas: orders.reduce((s, o) => s + o.delivery_fee_pesewas, 0),
  };
}

export function filterMerchantOrders(
  orders: CourierOrderResponse[], query: string, bucket: string,
): CourierOrderResponse[] {
  const q = query.trim().toLowerCase();
  return orders.filter((o) =>
    (bucket === "all" || orderBucket(o.status) === bucket) &&
    (!q || o.reference.toLowerCase().includes(q) ||
      o.status.toLowerCase().includes(q) ||
      o.payment_method.toLowerCase().includes(q)));
}

/** Client-side mirror of backend minimums; backend remains authority. */
export function applicationError(a: Partial<MerchantApplication>): string | null {
  const req: [keyof MerchantApplication, string, number][] = [
    ["legal_name", "Legal business name", 2], ["display_name", "Display name", 2],
    ["business_type", "Business type", 2], ["contact_phone", "Contact phone", 7],
    ["branch_name", "First branch name", 2], ["address_line_1", "Branch address", 3],
    ["area", "Area", 2], ["city", "City", 2],
  ];
  for (const [k, label, min] of req)
    if ((a[k] ?? "").toString().trim().length < min) return `${label} is required.`;
  if (a.contact_email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(a.contact_email.trim()))
    return "Contact email looks invalid.";
  return null;
}
export function branchError(b: Partial<BranchCreate>): string | null {
  const req: [keyof BranchCreate, string, number][] = [
    ["name", "Branch name", 2], ["address_line_1", "Address", 3],
    ["area", "Area", 2], ["city", "City", 2],
  ];
  for (const [k, label, min] of req)
    if ((b[k] ?? "").toString().trim().length < min) return `${label} is required.`;
  return null;
}

/* ---- Bulk quotes (approved merchants; quotes only, nothing booked) ---- */

export const MAX_BULK_LINES = 20;

export interface BulkPickup {
  address_text: string; area: string; city: string;
  latitude: number; longitude: number;
}

/** Pickup pin for bulk quotes: the branch's own coordinates when saved,
 *  else the preset pin for its area. Null when neither exists — the UI
 *  must say so instead of inventing a location. */
export function branchPickup(branch: MerchantBranch | undefined): BulkPickup | null {
  if (!branch) return null;
  const preset = PRESET_PLACES.find(
    (place) => place.area.toLowerCase() === branch.area.trim().toLowerCase());
  const latitude = branch.latitude ?? preset?.latitude;
  const longitude = branch.longitude ?? preset?.longitude;
  if (latitude == null || longitude == null) return null;
  return { address_text: branch.address_line_1, area: branch.area,
    city: branch.city, latitude, longitude };
}

export interface BulkLineError { line: number; message: string }
export interface BulkParseResult {
  payloads: CourierQuoteCreate[];
  /** 1-based source line for each payload, in payload order. */
  lines: number[];
  errors: BulkLineError[];
}

/** Parse bulk-quote lines: `recipient name, dropoff area, dropoff address,
 *  recipient phone, COD amount GH₵` — one delivery per line, max 20.
 *  The address may itself contain commas (everything between the area and
 *  the phone is joined back). Dropoff coordinates come from the preset
 *  pin for the named area, so an unknown area is a per-line error, never
 *  a guessed location. */
export function parseBulkLines(
  text: string,
  ctx: { senderName: string; senderPhone: string; pickup: BulkPickup;
    attested: boolean },
): BulkParseResult {
  const payloads: CourierQuoteCreate[] = [];
  const lines: number[] = [];
  const errors: BulkLineError[] = [];
  const rawLines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (rawLines.length > MAX_BULK_LINES)
    return { payloads, lines, errors: [{ line: 0,
      message: `At most ${MAX_BULK_LINES} lines per batch — you pasted ${rawLines.length}.` }] };
  rawLines.forEach((raw, i) => {
    const line = i + 1;
    const parts = raw.split(",").map((part) => part.trim());
    if (parts.length < 5) {
      errors.push({ line, message:
        "Use: recipient name, dropoff area, dropoff address, phone, COD amount GH₵" });
      return;
    }
    const [recipientName, area] = parts;
    const codRaw = parts[parts.length - 1];
    const phone = parts[parts.length - 2];
    const address = parts.slice(2, -2).join(", ");
    if (!recipientName || !address) {
      errors.push({ line, message: "Recipient name and dropoff address are required." });
      return;
    }
    const preset = PRESET_PLACES.find(
      (place) => place.area.toLowerCase() === area.toLowerCase());
    if (!preset) {
      errors.push({ line, message:
        `Unknown dropoff area “${area}”. Use one of: ${PRESET_PLACES.map((p) => p.area).join(", ")}.` });
      return;
    }
    const cod = parseGhsAmount(codRaw.replace(/^GH₵/i, ""));
    if (cod.error) {
      errors.push({ line, message: `COD amount: ${cod.error}` });
      return;
    }
    payloads.push({
      sender_name: ctx.senderName,
      sender_phone: normalizeGhanaPhone(ctx.senderPhone),
      recipient_name: recipientName,
      recipient_phone: normalizeGhanaPhone(phone),
      pickup: { ...ctx.pickup, landmark: null, ghana_post_gps: null },
      dropoff: { address_text: address, area: preset.area, city: "Accra",
        landmark: null, ghana_post_gps: null,
        latitude: preset.latitude, longitude: preset.longitude },
      package: { category: "PARCEL", description: "Merchant parcel",
        weight_kg: 1, size_band: "SMALL", declared_value_pesewas: 0,
        fragile: false, prohibited_items_attested: ctx.attested,
        attestation_version: "v1" },
      payment_method: "COD_CASH", delivery_fee_payer: "RECIPIENT",
      cod_amount_pesewas: cod.pesewas, declared_value_protection: false,
      leave_at_door: false, leave_at_door_instruction: null,
    });
    lines.push(line);
  });
  return { payloads, lines, errors };
}
