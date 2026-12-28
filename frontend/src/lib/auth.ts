/** Fired on window whenever the stored access token changes (login/logout/401). */
export const AUTH_CHANGED_EVENT = "yenkopa:auth-changed";

/** Header account label from the backend phone identity (no name field exists). */
export function formatAccountLabel(phoneE164: string | null | undefined, displayName?: string | null): string {
  if (displayName?.trim()) return displayName.trim();
  if (!phoneE164) return "Account";
  const digits = phoneE164.replace(/[^\d]/g, "");
  const local = digits.startsWith("233") && digits.length === 12
    ? `0${digits.slice(3)}` : digits;
  return local.length === 10
    ? `${local.slice(0, 3)} ${local.slice(3, 6)} ${local.slice(6)}`
    : phoneE164;
}

/** Only a 401 ends the session (after the refresh retry in the API
 *  client has also failed). A 403 is a permission answer, not expiry,
 *  and network/cold-start errors must not sign the user out. */
export const isSessionExpired = (status: number | undefined): boolean =>
  status === 401;

/** Post-login return path from route-gate state. Only same-site paths
 *  are honoured (no open redirect, no bounce back to /auth). */
export function safeReturnPath(from: unknown, fallback = "/book"): string {
  if (typeof from !== "string") return fallback;
  if (!from.startsWith("/") || from.startsWith("//")) return fallback;
  if (from === "/auth" || from.startsWith("/auth?") || from.startsWith("/auth#"))
    return fallback;
  return from;
}
