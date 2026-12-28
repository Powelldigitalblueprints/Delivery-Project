/**
 * Guest tracking entry: recipients have no account, only the share
 * link sent by SMS (…/t/<token>, backend also builds …/track/<token>).
 * Accept the full link or the bare token and route to /t/<token>,
 * which reads the public GET /track/{token} endpoint.
 *
 * There is no public lookup by order reference (e.g. PD-ABC123), so a
 * reference alone is rejected with an explanation instead of a 404.
 */
export type TrackingInputResult =
  | { ok: true; token: string; path: string }
  | { ok: false; error: string };

const TOKEN_RE = /^[A-Za-z0-9_-]{8,200}$/;
const REFERENCE_RE = /^[A-Z]{2,4}-[A-Z0-9]{4,10}$/i;

export function parseTrackingInput(raw: string): TrackingInputResult {
  const input = raw.trim();
  if (!input)
    return { ok: false, error: "Paste your tracking link, or enter the tracking token from the SMS." };
  // Full link (any host): take the segment after /t/ or /track/.
  const linkMatch = input.match(/\/(?:t|track)\/([A-Za-z0-9_-]+)(?:[/?#]|$)/);
  const token = linkMatch ? linkMatch[1] : input;
  if (REFERENCE_RE.test(token))
    return { ok: false, error: "That looks like an order reference. References cannot be tracked on their own — paste the tracking link from the SMS, or ask the sender to share it. Senders can track from My orders after signing in." };
  if (!TOKEN_RE.test(token))
    return { ok: false, error: "That does not look like a tracking link or token. Paste the full link from the SMS, exactly as received." };
  return { ok: true, token, path: `/t/${encodeURIComponent(token)}` };
}
