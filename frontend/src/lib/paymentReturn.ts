import type { CourierOrderResponse } from "../api/types";

/** Where BookPage stashes the order before redirecting to Bachs, so the
 *  return page can find it even when Bachs sends no query params back. */
export const PENDING_PAYMENT_KEY = "yenkopa.pending_payment";

export interface PendingPayment {
  orderId: string; reference: string; intentId?: string; at: number;
}

export function savePendingPayment(p: PendingPayment): void {
  try { localStorage.setItem(PENDING_PAYMENT_KEY, JSON.stringify(p)); } catch { /* private mode */ }
}
export function loadPendingPayment(): PendingPayment | null {
  try {
    const raw = localStorage.getItem(PENDING_PAYMENT_KEY);
    if (!raw) return null;
    const p = JSON.parse(raw) as PendingPayment;
    return p && typeof p.orderId === "string" ? p : null;
  } catch { return null; }
}
export function clearPendingPayment(): void {
  try { localStorage.removeItem(PENDING_PAYMENT_KEY); } catch { /* ignore */ }
}

export interface ReturnHints {
  orderId: string | null; reference: string | null;
  /** What the provider claims happened — a hint only; the backend
   *  webhook / payment_state is authoritative, never this param. */
  providerOutcome: "success" | "cancelled" | "failed" | null;
}

/** Bachs return params are not guaranteed; accept the common spellings. */
export function parseReturnParams(params: URLSearchParams): ReturnHints {
  const get = (...keys: string[]) => {
    for (const k of keys) { const v = params.get(k); if (v) return v; }
    return null;
  };
  const raw = (get("status", "payment_status", "outcome", "result") ?? "").toLowerCase();
  const providerOutcome =
    /cancel/.test(raw) ? "cancelled" as const
    : /fail|declin|error|expired/.test(raw) ? "failed" as const
    : /success|paid|complete|captured/.test(raw) ? "success" as const
    : params.has("cancelled") ? "cancelled" as const
    : null;
  return {
    orderId: get("order_id", "orderId", "order"),
    reference: get("reference", "order_reference", "ref"),
    providerOutcome,
  };
}

export type PaymentReturnState = "paid" | "pending" | "failed" | "unknown";

/** Classify from the backend order row (authoritative). */
export function classifyOrder(
  order: Pick<CourierOrderResponse, "payment_state" | "status"> | null,
  providerOutcome: ReturnHints["providerOutcome"] = null,
): PaymentReturnState {
  if (!order) return "unknown";
  const pay = order.payment_state.toUpperCase();
  const status = order.status.toUpperCase();
  if (pay === "PAID" || pay === "COLLECTED") return "paid";
  if (pay === "REFUNDED" || /CANCELLED|EXPIRED|FAILED/.test(status)) return "failed";
  // Provider says the customer cancelled/failed and the backend has not
  // captured: offer retry instead of polling forever. A later webhook
  // capture still wins because PAID is checked first on every poll.
  if (providerOutcome === "cancelled" || providerOutcome === "failed") return "failed";
  return "pending";
}

/** Find the returning order in the customer's order list. Falls back to
 *  the most recent unpaid MOMO_PREPAID order when no id/reference is known. */
export function findReturnOrder(
  orders: CourierOrderResponse[],
  hints: { orderId: string | null; reference: string | null },
): CourierOrderResponse | null {
  if (hints.orderId) {
    const byId = orders.find((o) => o.id === hints.orderId);
    if (byId) return byId;
  }
  if (hints.reference) {
    const byRef = orders.find((o) => o.reference === hints.reference);
    if (byRef) return byRef;
  }
  if (hints.orderId || hints.reference) return null; // named but not ours/found
  const unpaid = orders.filter((o) => o.payment_method === "MOMO_PREPAID"
    && o.payment_state.toUpperCase() !== "PAID");
  return unpaid.sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
}
