/** Phase 4 admin workspace (master brief §6/§7) — pure view logic.
 *  All values derive from existing board/claims/money payloads; nothing
 *  is invented. Client-side search/filter/pagination until backend B7. */
import type { AdminBoard, BoardRider, BoardTask } from "./admin";
import { ACTIVE_STATUSES, codSummary } from "./admin";

export type AdminTab = "overview" | "live" | "deliveries" | "riders"
  | "merchants" | "customers" | "finance" | "claims" | "reports"
  | "settings" | "audit";
export const ADMIN_TABS: Array<[AdminTab, string]> = [
  ["overview", "Overview"], ["live", "Live operations"],
  ["deliveries", "Deliveries"], ["riders", "Riders"],
  ["merchants", "Merchants"], ["customers", "Customers"],
  ["finance", "Finance"], ["claims", "Claims"], ["reports", "Reports"],
  ["settings", "Settings"], ["audit", "Audit"],
];
const LEGACY: Record<string, AdminTab> = {
  board: "live", tasks: "deliveries", money: "finance", config: "settings",
};
export function adminTabFromSearch(search: string): AdminTab {
  const t = new URLSearchParams(search).get("tab") ?? "";
  if (ADMIN_TABS.some(([id]) => id === t)) return t as AdminTab;
  return LEGACY[t] ?? "overview";
}

export interface OverviewKpis {
  activeDeliveries: number; unassigned: number; searching: number;
  availableRiders: number; busyRiders: number; onlineRiders: number;
  codOutstandingPesewas: number; codOverdue: number;
  openClaims: number; paymentIssues: number; liveOffers: number;
}
export function overviewKpis(
  board: AdminBoard | null,
  claims: Array<{ status: string }>,
  intents: Array<{ status: string }>,
  collections: Parameters<typeof codSummary>[0],
  nowMs: number,
): OverviewKpis {
  const tasks = board?.tasks ?? [];
  const riders = board?.riders ?? [];
  const cod = codSummary(collections, nowMs);
  return {
    activeDeliveries: tasks.filter((t) =>
      (ACTIVE_STATUSES as readonly string[]).includes(t.status)).length,
    unassigned: tasks.filter((t) => !t.riderId
      && (ACTIVE_STATUSES as readonly string[]).includes(t.status)).length,
    searching: tasks.filter((t) => t.status === "SEARCHING").length,
    availableRiders: riders.filter((r) => r.isOnline
      && r.status === "APPROVED" && !r.activeTaskReference).length,
    busyRiders: riders.filter((r) => r.activeTaskReference).length,
    onlineRiders: riders.filter((r) => r.isOnline).length,
    codOutstandingPesewas: cod.outstandingPesewas,
    codOverdue: cod.overdueCount,
    openClaims: claims.filter((c) =>
      ["SUBMITTED", "UNDER_REVIEW", "APPROVED"].includes(c.status)).length,
    paymentIssues: intents.filter((i) =>
      ["FAILED", "EXPIRED", "UNDERPAID"].includes(i.status)).length,
    liveOffers: (board?.offers ?? []).filter((o) => o.status === "OFFERED"
      && Date.parse(o.expiresAt) > nowMs).length,
  };
}

export interface TaskFilter { query: string; status: string; payment: string }
export function filterTasks(tasks: BoardTask[], f: TaskFilter): BoardTask[] {
  const q = f.query.trim().toLowerCase();
  return tasks.filter((t) =>
    (f.status === "ALL" || t.status === f.status)
    && (f.payment === "ALL" || t.paymentMethod === f.payment)
    && (!q || [t.reference, t.pickupArea, t.dropoffArea,
      t.riderName ?? "unassigned"].join(" ").toLowerCase().includes(q)));
}
export function paginate<T>(items: T[], page: number, perPage = 10) {
  const pages = Math.max(1, Math.ceil(items.length / perPage));
  const p = Math.min(Math.max(1, page), pages);
  return { page: p, pages, rows: items.slice((p - 1) * perPage, p * perPage) };
}

/** Live-map filters: task status + rider; riders optionally online-only. */
export function filterBoard(board: AdminBoard,
  f: { status: string; riderId: string; onlineOnly: boolean }):
  { riders: BoardRider[]; tasks: BoardTask[] } {
  return {
    riders: board.riders.filter((r) =>
      (!f.onlineOnly || r.isOnline)
      && (f.riderId === "ALL" || r.riderId === f.riderId)),
    tasks: board.tasks.filter((t) =>
      (f.status === "ALL" || t.status === f.status)
      && (f.riderId === "ALL" || t.riderId === f.riderId)),
  };
}
export function filterRiders<T extends { first_name: string; last_name: string; status: string }>(
  riders: T[], query: string, status: string): T[] {
  const q = query.trim().toLowerCase();
  return riders.filter((r) => (status === "ALL" || r.status === status)
    && (!q || `${r.first_name} ${r.last_name}`.toLowerCase().includes(q)));
}
export const distinct = (values: string[]) => [...new Set(values)].sort();
