/**
 * Rider-card helpers: photo, rating and the D7 call reveal.
 *
 * Phone discipline (D7): the rider's number is never in a tracking
 * payload. The sender taps "Call rider", the backend logs the reveal
 * and only then returns the number — and only while a rider is
 * actively assigned. The anonymous recipient share link has no call
 * action: there is no viewer to log.
 */

/** Statuses in which a rider is actively assigned (mirrors backend
 *  ACTIVE_ASSIGNMENT_STATUSES). */
export const ACTIVE_ASSIGNMENT_STATUSES = [
  "ASSIGNED", "ARRIVING_PICKUP", "PICKED_UP", "EN_ROUTE",
  "ARRIVING_DROPOFF", "UNABLE_TO_DELIVER", "RETURNING",
] as const;

export function isActivelyAssigned(status: string): boolean {
  return (ACTIVE_ASSIGNMENT_STATUSES as readonly string[]).includes(status);
}

/** Show the call action only to the signed-in sender, only while the
 *  rider is actively assigned. Recipients never see it. */
export function canRevealRiderContact(
  audience: "recipient" | "sender",
  status: string,
): boolean {
  return audience === "sender" && isActivelyAssigned(status);
}

export interface PhotoCandidate {
  url: string;
  expiresAtMs: number | null;
}

/**
 * Keep showing the current presigned photo URL while it is still
 * valid: tracking polls/WS re-sign the URL every update, and swapping
 * the <img> src each time would refetch and flicker. Adopt the new
 * URL only when there is none yet, the current one has expired (or
 * is about to), or the backend stopped sending one.
 */
export function stablePhotoUrl(
  current: PhotoCandidate | null,
  nextUrl: string | null | undefined,
  nextExpiresAt: string | null | undefined,
  nowMs: number,
): PhotoCandidate | null {
  if (!nextUrl) return null;
  const next: PhotoCandidate = {
    url: nextUrl,
    expiresAtMs: nextExpiresAt ? Date.parse(nextExpiresAt) : null,
  };
  if (!current) return next;
  if (current.url === next.url) return current;
  const currentValid =
    current.expiresAtMs == null || current.expiresAtMs - nowMs > 30_000;
  return currentValid ? current : next;
}

/** Initial-avatar fallback letter when there is no approved photo. */
export function riderInitial(firstName: string): string {
  return (firstName.trim().slice(0, 1) || "R").toUpperCase();
}
