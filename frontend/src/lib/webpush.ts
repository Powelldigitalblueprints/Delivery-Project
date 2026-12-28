/** Web Push (VAPID) browser helpers.
 *
 * Pure helpers are unit-tested; the component owns the browser calls.
 * The public key comes from GET /push/config at opt-in time — it is
 * never baked into the bundle, so rotating keys needs no rebuild and
 * an unconfigured backend honestly reports enabled=false.
 */

export type PushAudience = "rider" | "sender";

export type PushOptInState =
  | "checking"
  | "unsupported"
  | "not-configured"
  | "denied"
  | "subscribed"
  | "unsubscribed"
  | "error";

/** base64url VAPID public key -> applicationServerKey bytes. */
export function urlBase64ToUint8Array(base64Url: string): Uint8Array {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const base64 = (base64Url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

export function isValidVapidPublicKey(value: string | null | undefined): boolean {
  if (!value) return false;
  try {
    const bytes = urlBase64ToUint8Array(value);
    return bytes.length === 65 && bytes[0] === 0x04;
  } catch {
    return false;
  }
}

/** Browser capability gate. iOS Safari needs the installed PWA
 * (Add to Home Screen, iOS 16.4+) before PushManager exists. */
export function pushSupported(env: {
  hasServiceWorker: boolean;
  hasPushManager: boolean;
  hasNotification: boolean;
  isSecureContext: boolean;
}): boolean {
  return env.hasServiceWorker && env.hasPushManager
    && env.hasNotification && env.isSecureContext;
}

export function derivePushState(input: {
  supported: boolean;
  configured: boolean | null;
  permission: NotificationPermission | "unknown";
  hasSubscription: boolean;
}): PushOptInState {
  if (!input.supported) return "unsupported";
  if (input.configured === null) return "checking";
  if (!input.configured) return "not-configured";
  if (input.permission === "denied") return "denied";
  return input.hasSubscription ? "subscribed" : "unsubscribed";
}

export interface PushSubscriptionPayload {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

/** PushSubscription.toJSON() -> backend payload, or null if incomplete. */
export function subscriptionPayload(
  sub: { endpoint?: string; keys?: { p256dh?: string; auth?: string } } | null,
): PushSubscriptionPayload | null {
  if (!sub?.endpoint || !sub.keys?.p256dh || !sub.keys?.auth) return null;
  return {
    endpoint: sub.endpoint,
    keys: { p256dh: sub.keys.p256dh, auth: sub.keys.auth },
  };
}

/** Only same-site paths from a push payload may be navigated to. */
export function safePushUrl(url: unknown, fallback = "/"): string {
  if (typeof url !== "string") return fallback;
  if (!url.startsWith("/") || url.startsWith("//")) return fallback;
  return url;
}

export function pushCopy(audience: PushAudience): {
  title: string; blurb: string; enableLabel: string;
} {
  return audience === "rider"
    ? {
        title: "Offer notifications",
        blurb: "Get a phone notification the moment a delivery offer "
          + "arrives, even when YenkoPa is in the background. Offers "
          + "still expire in 25 seconds.",
        enableLabel: "Turn on offer notifications",
      }
    : {
        title: "Delivery notifications",
        blurb: "Get a phone notification when a rider is assigned "
          + "and when your package is delivered.",
        enableLabel: "Turn on delivery notifications",
      };
}
