/**
 * Rider job-flow rules mirroring backend slice 4/5/7 config on main
 * (verified 2026-12-24): D5 sequential offers (25 s expiry, rings
 * 2/4/7 km, 10-min search), location freshness 60 s, code attempts
 * max 5 then lock, 5-min dropoff wait before unable-to-deliver,
 * D9 COD cash <= GH₵500/order, rider cash cap GH₵1,000 (probation
 * GH₵500 cap / GH₵200 per order), remit same day by 22:00 (within
 * 4 h once cap hit). Backend remains authoritative; these helpers
 * drive honest UI states and are unit-tested.
 */
import type { LatLng } from "./pricing";

export const RIDER_RULES = {
  offerExpirySeconds: 25,
  ringRadiiM: [2000, 4000, 7000] as const,
  searchTimeoutSeconds: 600,
  /** Post location at least this often while online/on a job. */
  heartbeatSeconds: 15,
  /** Backend dispatch eligibility: fix must be <= 60 s old. */
  locationFreshnessSeconds: 60,
  codeMaxAttempts: 5,
  waitFreeMinutes: 5,
  codCashMaxPerOrderPesewas: 50000,
  codRiderCashCapPesewas: 100000,
  codProbationCashCapPesewas: 50000,
  codProbationMaxPerOrderPesewas: 20000,
  remitDeadlineTime: "22:00",
  remitAfterCapHours: 4,
} as const;

export type JobStatus =
  | "ASSIGNED" | "ARRIVING_PICKUP" | "PICKED_UP" | "EN_ROUTE"
  | "ARRIVING_DROPOFF" | "UNABLE_TO_DELIVER" | "RETURNING"
  | "DELIVERED" | "RETURNED" | string;

export const JOB_STEPS = [
  { status: "ASSIGNED", label: "Navigate to pickup" },
  { status: "ARRIVING_PICKUP", label: "Arriving pickup — pickup code" },
  { status: "PICKED_UP", label: "Picked up — depart" },
  { status: "EN_ROUTE", label: "En route to dropoff" },
  { status: "ARRIVING_DROPOFF", label: "Arriving dropoff — PIN + COD" },
  { status: "DELIVERED", label: "Delivered" },
] as const;

/** Index into JOB_STEPS for the progress strip; -1 for return branch. */
export function jobStepIndex(status: JobStatus): number {
  if (status === "UNABLE_TO_DELIVER" || status === "RETURNING" || status === "RETURNED")
    return -1;
  const i = JOB_STEPS.findIndex((s) => s.status === status);
  return i >= 0 ? i : 0;
}

export const isTerminalJob = (status: JobStatus): boolean =>
  ["DELIVERED", "RETURNED", "CANCELLED_BY_SENDER", "CANCELLED_BY_RIDER",
   "CANCELLED_BY_SYSTEM", "EXPIRED_NO_RIDER"].includes(status);

/** Which primary action the rider can take next (mirrors state machine). */
export type RiderAction =
  | "arrive-pickup" | "confirm-pickup" | "depart" | "arrive-dropoff"
  | "complete" | "wait-return-instruction" | "return-complete" | "none";

export function nextRiderAction(status: JobStatus): RiderAction {
  switch (status) {
    case "ASSIGNED": return "arrive-pickup";
    case "ARRIVING_PICKUP": return "confirm-pickup";
    case "PICKED_UP": return "depart";
    case "EN_ROUTE": return "arrive-dropoff";
    case "ARRIVING_DROPOFF": return "complete";
    // UNABLE -> RETURNING is sender/system only in the backend; the
    // rider waits for that instruction, then proves return by code.
    case "UNABLE_TO_DELIVER": return "wait-return-instruction";
    case "RETURNING": return "return-complete";
    default: return "none";
  }
}

/** Navigation deep links (free, no API key). Coordinates only. */
export function googleMapsDirectionsUrl(dest: LatLng): string {
  return `https://www.google.com/maps/dir/?api=1&destination=${dest.latitude},${dest.longitude}&travelmode=driving`;
}
export function osmDirectionsUrl(dest: LatLng): string {
  return `https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route=%3B${dest.latitude}%2C${dest.longitude}`;
}

export function offerSecondsLeft(expiresAt: string, nowMs: number): number {
  return Math.max(0, Math.ceil((new Date(expiresAt).getTime() - nowMs) / 1000));
}
export const offerExpired = (expiresAt: string, nowMs: number): boolean =>
  new Date(expiresAt).getTime() <= nowMs;

/** Location heartbeat freshness vs the 60 s dispatch eligibility rule. */
export function locationAgeSeconds(lastAtMs: number | null, nowMs: number): number | null {
  return lastAtMs == null ? null : Math.max(0, Math.floor((nowMs - lastAtMs) / 1000));
}
export function locationIsStale(lastAtMs: number | null, nowMs: number): boolean {
  const age = locationAgeSeconds(lastAtMs, nowMs);
  return age == null || age > RIDER_RULES.locationFreshnessSeconds;
}

export interface CodeAttemptState {
  attemptsUsed: number | null;
  attemptsLeft: number | null;
  locked: boolean;
}

/**
 * Backend code errors carry a stable code (CODE_MISMATCH /
 * PICKUP_CODE_MISMATCH / CODE_LOCKED) and detail text
 * "Code does not match (attempt N of 5)". JobResponse does not expose
 * attempt counters, so the UI parses the error — flagged contract gap.
 */
export function parseCodeAttempt(errorCode: string | null | undefined,
  message: string): CodeAttemptState {
  if (errorCode === "CODE_LOCKED" || /too many wrong attempts/i.test(message))
    return { attemptsUsed: RIDER_RULES.codeMaxAttempts, attemptsLeft: 0, locked: true };
  const m = message.match(/attempt (\d+) of (\d+)/i);
  if (m) {
    const used = Number(m[1]); const max = Number(m[2]);
    return { attemptsUsed: used, attemptsLeft: Math.max(0, max - used),
      locked: used >= max };
  }
  return { attemptsUsed: null, attemptsLeft: null, locked: false };
}

export const isFourDigitCode = (v: string): boolean => /^\d{4}$/.test(v.trim());

/** D10: without-PIN completion needs BOTH photo and reason, flagged. */
export function validateWithoutPin(input: {
  reason: string; proofPhotoKey: string | null;
}): string | null {
  if (!input.reason.trim()) return "Give a reason for delivering without the PIN.";
  if (!input.proofPhotoKey) return "Add a proof photo — without-PIN delivery is flagged for review and needs photo + reason.";
  return null;
}

export function validateUnableToDeliver(input: {
  reason: string; contactAttempts: number; waitedSeconds: number | null;
}): string | null {
  if (input.reason.trim().length < 3) return "Give a reason (at least 3 characters).";
  if (input.contactAttempts < 1) return "Log at least one contact attempt (call/message) first.";
  const need = RIDER_RULES.waitFreeMinutes * 60;
  if (input.waitedSeconds != null && input.waitedSeconds < need)
    return `Wait at the dropoff first — ${Math.ceil((need - input.waitedSeconds) / 60)} min left of the ${RIDER_RULES.waitFreeMinutes}-minute wait.`;
  return null;
}

export type CodCapLevel = "ok" | "near" | "at-cap" | "overdue";
export function codCapLevel(outstandingPesewas: number, capPesewas: number,
  overduePesewas = 0): CodCapLevel {
  if (overduePesewas > 0) return "overdue";
  if (capPesewas > 0 && outstandingPesewas >= capPesewas) return "at-cap";
  if (capPesewas > 0 && outstandingPesewas >= capPesewas * 0.8) return "near";
  return "ok";
}
export const codCapPercent = (outstandingPesewas: number, capPesewas: number): number =>
  capPesewas > 0 ? Math.min(100, Math.round((outstandingPesewas / capPesewas) * 100)) : 0;

export interface EarningsEntry {
  taskId: string; reference: string; completedAt: string;
  earningsPesewas: number; codCollectedPesewas: number;
}

/**
 * Today / this-week aggregation. CONTRACT GAP: backend
 * GET /riders/me/earnings returns totals only (owed, fee cash held,
 * COD outstanding/cap, completed count) — no today/week/per-job rows.
 * Mock mode supplies sample entries; live UI shows the gap, not fakes.
 */
export function summariseEarnings(entries: EarningsEntry[], now: Date): {
  todayPesewas: number; weekPesewas: number; todayJobs: number; weekJobs: number;
} {
  const startOfDay = new Date(now); startOfDay.setHours(0, 0, 0, 0);
  const startOfWeek = new Date(startOfDay);
  const dow = (startOfWeek.getDay() + 6) % 7; // Monday start
  startOfWeek.setDate(startOfWeek.getDate() - dow);
  let todayPesewas = 0, weekPesewas = 0, todayJobs = 0, weekJobs = 0;
  for (const e of entries) {
    const at = new Date(e.completedAt).getTime();
    if (at >= startOfDay.getTime()) { todayPesewas += e.earningsPesewas; todayJobs++; }
    if (at >= startOfWeek.getTime()) { weekPesewas += e.earningsPesewas; weekJobs++; }
  }
  return { todayPesewas, weekPesewas, todayJobs, weekJobs };
}
