/** Phase 5 merchant workspace helpers. Only existing backend contracts:
 *  GET/POST/PATCH /merchants/me(+branches) and own courier orders.
 *  Bulk booking, settlements and invoices have NO backend yet — the UI
 *  says so plainly and never derives fake settlement figures. */
import { bucketCounts, orderBucket } from "./customer";
import type { CourierOrderResponse } from "../api/types";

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

export const MERCHANT_TABS = ["overview", "deliveries", "branches", "profile"] as const;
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
 *  balance (no settlements backend yet). */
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
