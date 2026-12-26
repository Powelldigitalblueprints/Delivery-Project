/**
 * F4 admin pure logic — mirrors backend slice 8 / D4 / D5 / D9 rules.
 * Board/task/dispatch/pricing/audit reads are live backend endpoints
 * (deliveries.ops / deliveries.audit); mock mode supplies SAMPLE data.
 */
import { PRICING } from "./pricing";

export const TERMINAL_STATUSES = ["DELIVERED", "RETURNED",
  "CANCELLED_BY_SENDER", "CANCELLED_BY_RIDER", "CANCELLED_BY_SYSTEM",
  "EXPIRED_NO_RIDER"] as const;
export const ACTIVE_STATUSES = ["SEARCHING", "ASSIGNED", "ARRIVING_PICKUP",
  "PICKED_UP", "EN_ROUTE", "ARRIVING_DROPOFF", "UNABLE_TO_DELIVER",
  "RETURNING"] as const;

/** Exhaustive forceable edges (admin_ops slice 8). Proof edges
 *  (→PICKED_UP/DELIVERED/RETURNED) are never forceable. */
const FORCE_EDGES: Record<string, string[]> = {
  DRAFT_QUOTE: ["SEARCHING"],
  SEARCHING: ["ASSIGNED", "EXPIRED_NO_RIDER"],
  ASSIGNED: ["ARRIVING_PICKUP", "SEARCHING"],
  ARRIVING_PICKUP: ["SEARCHING"],
  PICKED_UP: ["EN_ROUTE"],
  EN_ROUTE: ["ARRIVING_DROPOFF"],
  ARRIVING_DROPOFF: ["UNABLE_TO_DELIVER"],
  UNABLE_TO_DELIVER: ["RETURNING"],
};
export function forceableTargets(status: string): string[] {
  if ((TERMINAL_STATUSES as readonly string[]).includes(status)) return [];
  return [...(FORCE_EDGES[status] ?? []), "CANCELLED_BY_SYSTEM"];
}
export const forceNeedsRider = (to: string) => to === "ASSIGNED";
export const reassignNeedsCustodyNote = (status: string) =>
  ["PICKED_UP", "EN_ROUTE", "ARRIVING_DROPOFF", "UNABLE_TO_DELIVER",
   "RETURNING"].includes(status);

/* ---- Board shapes (GET /admin/ops/board; SAMPLE in mock) ---- */
export interface BoardRider {
  riderId: string; name: string; status: string; isOnline: boolean;
  latitude: number | null; longitude: number | null;
  lastLocationAt: string | null; activeTaskReference: string | null;
  codOutstandingPesewas: number; codCapPesewas: number;
  documents: Array<{ type: string; status: string; expiresOn: string | null }>;
}
export interface BoardTask {
  taskId: string; orderId: string; reference: string; status: string;
  riderId: string | null; riderName: string | null;
  pickupArea: string; dropoffArea: string;
  pickup: { latitude: number; longitude: number };
  dropoff: { latitude: number; longitude: number };
  paymentMethod: string; codAmountPesewas: number;
  deliveryFeePesewas: number; declaredValuePesewas: number;
  protectionSelected: boolean; createdAt: string; updatedAt: string;
  timeline: Array<{ status: string; at: string; note?: string }>;
}
export interface DispatchOfferView {
  offerId: string; taskId: string; reference: string; riderName: string;
  status: string; ringM: number; offeredAt: string; expiresAt: string;
  distanceToPickupM: number | null;
}
export interface AdminBoard {
  riders: BoardRider[]; tasks: BoardTask[]; offers: DispatchOfferView[];
  generatedAt: string;
}
/** GET /admin/ops/dispatch-monitor diagnostics: why each rider is or
 *  is not eligible for a SEARCHING task (no phone/address/coords). */
export interface RiderEligibility {
  riderId: string; riderName: string; eligible: boolean;
  isReoffer: boolean; reasons: string[]; isOnline: boolean;
  locationAgeSeconds: number | null; locationAccuracyM: number | null;
  distanceToPickupM: number | null;
}
export interface TaskDiagnostics {
  taskId: string; reference: string | null; pickupArea: string | null;
  searchingStartedAt: string | null; riders: RiderEligibility[];
}
export interface DispatchMonitor {
  onlineRiders: number; searchingTasks: number; liveOffers: number;
  diagnostics: TaskDiagnostics[];
}

export interface AdminAlert {
  id: string; severity: "critical" | "warning"; kind: string;
  title: string; detail: string; reference?: string;
}
export const STALE_RIDER_SECONDS = 60;
export const STUCK_SEARCHING_MINUTES = 5;
export const STUCK_TASK_MINUTES = 45;

export function deriveAlerts(board: AdminBoard, nowMs: number): AdminAlert[] {
  const alerts: AdminAlert[] = [];
  for (const r of board.riders) {
    if (r.isOnline) {
      const age = r.lastLocationAt
        ? (nowMs - Date.parse(r.lastLocationAt)) / 1000 : Infinity;
      if (age > STALE_RIDER_SECONDS) alerts.push({
        id: `stale-${r.riderId}`, severity: "warning", kind: "STALE_RIDER",
        title: `${r.name} location stale`,
        detail: `Online but no fix for ${Math.round(age)}s — dispatch needs ≤${STALE_RIDER_SECONDS}s.` });
    }
    if (r.codOutstandingPesewas >= r.codCapPesewas) alerts.push({
      id: `cap-${r.riderId}`, severity: "critical", kind: "CASH_CAP",
      title: `${r.name} at COD cash cap`,
      detail: "Blocked from new COD offers until remit (D9)." });
    else if (r.codOutstandingPesewas >= r.codCapPesewas * 0.8) alerts.push({
      id: `capnear-${r.riderId}`, severity: "warning", kind: "CASH_CAP_NEAR",
      title: `${r.name} near COD cash cap`,
      detail: "≥80% of cap held — chase remit before blocking." });
  }
  for (const t of board.tasks) {
    const ageMin = (nowMs - Date.parse(t.updatedAt)) / 60e3;
    const createdMin = (nowMs - Date.parse(t.createdAt)) / 60e3;
    if (t.status === "SEARCHING" && createdMin > STUCK_SEARCHING_MINUTES)
      alerts.push({ id: `search-${t.taskId}`, severity: "critical",
        kind: "NO_RIDER", title: `${t.reference} searching ${Math.round(createdMin)} min`,
        detail: "No rider accepted — check online riders / force-assign.",
        reference: t.reference });
    else if (!(TERMINAL_STATUSES as readonly string[]).includes(t.status)
        && t.status !== "SEARCHING" && ageMin > STUCK_TASK_MINUTES)
      alerts.push({ id: `stuck-${t.taskId}`, severity: "warning",
        kind: "STUCK_TASK", title: `${t.reference} stuck in ${t.status}`,
        detail: `No progress for ${Math.round(ageMin)} min.`,
        reference: t.reference });
  }
  for (const o of board.offers) {
    if (o.status === "OFFERED" && Date.parse(o.expiresAt) <= nowMs)
      alerts.push({ id: `offer-${o.offerId}`, severity: "warning",
        kind: "OFFER_EXPIRED", title: `Offer for ${o.reference} expired`,
        detail: `${o.riderName} did not respond in 25s — cascade expected.`,
        reference: o.reference });
  }
  return alerts.sort((a, b) =>
    (a.severity === b.severity ? 0 : a.severity === "critical" ? -1 : 1));
}

export function dispatchStats(board: AdminBoard, nowMs: number) {
  const live = board.offers.filter((o) => o.status === "OFFERED"
    && Date.parse(o.expiresAt) > nowMs);
  return {
    onlineRiders: board.riders.filter((r) => r.isOnline).length,
    activeTasks: board.tasks.filter((t) =>
      (ACTIVE_STATUSES as readonly string[]).includes(t.status)).length,
    searching: board.tasks.filter((t) => t.status === "SEARCHING").length,
    liveOffers: live.length,
    expiredOffers: board.offers.filter((o) => o.status === "EXPIRED"
      || (o.status === "OFFERED" && Date.parse(o.expiresAt) <= nowMs)).length,
    declinedOffers: board.offers.filter((o) => o.status === "DECLINED").length,
  };
}

/* ---- Claims D4 ---- */
export function claimEntitlement(c: {
  claimed_amount_pesewas: number; cover_cap_pesewas: number;
  delivery_fee_pesewas: number;
}) {
  const goods = Math.min(c.claimed_amount_pesewas, c.cover_cap_pesewas);
  return { goodsPesewas: goods, feeRefundPesewas: c.delivery_fee_pesewas,
    totalPesewas: goods + c.delivery_fee_pesewas };
}
export function validateClaimApprove(c: {
  claimed_amount_pesewas: number; cover_cap_pesewas: number;
  delivery_fee_pesewas: number;
}, goods: number | null, fee: number | null): string | null {
  const e = claimEntitlement(c);
  if (goods != null && (goods < 0 || goods > e.goodsPesewas))
    return `Goods approval cannot exceed cover entitlement.`;
  if (fee != null && (fee < 0 || fee > e.feeRefundPesewas))
    return "Fee refund cannot exceed the delivery fee.";
  if ((goods ?? e.goodsPesewas) + (fee ?? e.feeRefundPesewas) <= 0)
    return "Approved total must be positive; reject instead.";
  return null;
}
export const claimDaysLeft = (deadlineIso: string, nowMs: number) =>
  Math.ceil((Date.parse(deadlineIso) - nowMs) / 86400e3);

/* ---- Money / COD reconciliation ---- */
export function codSummary(collections: Array<{
  method: string; outstanding_pesewas: number; remit_due_at: string | null;
  rider_id: string;
}>, nowMs: number) {
  const cash = collections.filter((c) => c.method === "CASH");
  const overdue = cash.filter((c) => c.outstanding_pesewas > 0
    && c.remit_due_at && Date.parse(c.remit_due_at) < nowMs);
  const byRider = new Map<string, number>();
  for (const c of cash) byRider.set(c.rider_id,
    (byRider.get(c.rider_id) ?? 0) + c.outstanding_pesewas);
  return {
    outstandingPesewas: cash.reduce((s, c) => s + c.outstanding_pesewas, 0),
    overdueCount: overdue.length,
    overduePesewas: overdue.reduce((s, c) => s + c.outstanding_pesewas, 0),
    ridersHolding: [...byRider.entries()]
      .filter(([, v]) => v > 0)
      .map(([riderId, pesewas]) => ({ riderId, pesewas,
        capPercent: Math.round((pesewas / 100000) * 100) }))
      .sort((a, b) => b.pesewas - a.pesewas),
  };
}

/* ---- Pricing/config view (GET /admin/ops/pricing-config) ---- */
import type { PricingConfigResponse } from "../api/types";
export function pricingConfigRows(
  config?: PricingConfigResponse | null,
): Array<[string, string, string]> {
  const g = (p: number) => `GH₵${(p / 100).toFixed(2)}`;
  if (!config) return [
    ["Base fare", g(PRICING.baseFarePesewas), "D1 aggressive set"],
    ["Per km", g(PRICING.perKmPesewas), "distance = haversine × 1.3"],
    ["Minimum fare", g(PRICING.minimumFarePesewas), "no surge (D6, cap 1.25×)"],
    ["Rider share", `${PRICING.riderSharePercent}% (min ${g(PRICING.riderMinimumPesewas)})`, "D3"],
    ["Cancel fee en route", g(PRICING.cancelFeeEnRoutePesewas), "D2; wait 5 min free then GH₵0.40/min cap GH₵8"],
    ["COD cash", `fee ${g(PRICING.codCashFeePesewas)}, goods ≤ ${g(PRICING.codCashMaxPesewas)}`, "D9; rider cash cap GH₵1,000"],
    ["COD MoMo", `goods ≤ ${g(PRICING.codMomoMaxPesewas)}, sender bears 3.5%`, "F-D4; backend settlement F5"],
    ["Included cover", g(PRICING.includedCoverPesewas), "D4; protection 3% (min GH₵5) to GH₵2,000"],
    ["Dispatch offers", "25s, rings 2/4/7 km, 10-min expiry", "D5 sequential"],
  ];
  return [
    ["Pricing version", config.pricing_version, "snapshotted per quote"],
    ["Base fare", g(config.base_fare_pesewas), "D1 aggressive set"],
    ["Per km", g(config.per_km_pesewas), `distance = haversine × ${config.road_factor}`],
    ["Minimum fare", g(config.minimum_fare_pesewas),
      config.surge_enabled ? `surge ${config.surge_multiplier}× (cap ${config.surge_max_multiplier}×)`
        : `no surge (D6, cap ${config.surge_max_multiplier}×)`],
    ["Rider share", `${config.rider_share_percent}% (min ${g(config.rider_minimum_pesewas)})`, "D3"],
    ["Cancel fee en route", g(config.cancel_fee_en_route_pesewas),
      `D2; wait ${config.wait_free_minutes} min free then ${g(config.wait_per_minute_pesewas)}/min cap ${g(config.wait_cap_pesewas)}`],
    ["COD cash", `fee ${g(config.cod_fee_pesewas)}, goods ≤ ${g(config.cod_cash_max_per_order_pesewas)}`,
      `D9; rider cash cap ${g(config.cod_rider_cash_cap_pesewas)}, remit ${config.cod_remit_deadline_time}`],
    ["COD MoMo", `goods ≤ ${g(config.cod_momo_max_per_order_pesewas)}, sender bears 3.5%`, "F-D4"],
    ["Included cover", g(config.liability_included_cover_pesewas),
      `D4; protection ${config.liability_protection_rate_bps / 100}% (min ${g(config.liability_protection_min_pesewas)}) to ${g(config.liability_protected_max_declared_pesewas)}`],
    ["Dispatch offers",
      `${config.dispatch_offer_expiry_seconds}s, rings ${config.dispatch_ring_radii_m.map((m) => m / 1000).join("/")} km, ${config.dispatch_search_timeout_seconds / 60}-min expiry`,
      "D5 sequential"],
  ];
}

/** Role gate helper: /auth/me now returns roles+permissions; UI gating
 *  is advisory — 401/403 from endpoints is the real boundary. */
export const ADMIN_PERMISSIONS = ["riders.review", "merchants.review",
  "deliveries.ops", "deliveries.audit", "claims.review", "claims.pay",
  "money.reconcile", "money.payout", "money.refund"] as const;
export function adminAccessState(mode: "mock" | "live",
  errorStatus: number | null): "sample" | "checking" | "denied" | "ok" {
  if (mode === "mock") return "sample";
  if (errorStatus === 401 || errorStatus === 403) return "denied";
  return errorStatus == null ? "checking" : "ok";
}
export const reasonValid = (r: string) => r.trim().length >= 3;
