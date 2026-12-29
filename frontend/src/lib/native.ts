/** Native (Capacitor Android) bridge — fail-closed everywhere.
 *
 * On the web/PWA every function is a no-op returning a typed
 * "unavailable" result, so existing flows are untouched. On Android:
 * - background geolocation (rider online/job) via
 *   @capacitor-community/background-geolocation foreground service;
 * - FCM push via @capacitor/push-notifications, which only registers
 *   once google-services.json is added locally by Abdul — it is never
 *   committed, so a build without it honestly reports not-configured
 *   instead of pretending push works.
 * Plugins are dynamically imported so the web bundle stays lean.
 */
import { Capacitor, registerPlugin } from "@capacitor/core";
import type { BackgroundGeolocationPlugin } from "@capacitor-community/background-geolocation";

const BackgroundGeolocation =
  registerPlugin<BackgroundGeolocationPlugin>("BackgroundGeolocation");

export const isNativeApp = (): boolean => Capacitor.isNativePlatform();

export type NativeResult<T> =
  | { ok: true; value: T }
  | { ok: false; reason: "web" | "denied" | "not-configured" | "error" };

export interface NativeFix {
  latitude: number;
  longitude: number;
  accuracy: number | null;
  timestamp: number;
}

/** Pure: validate/normalise a plugin location payload. */
export function toNativeFix(raw: unknown): NativeFix | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const lat = Number(r.latitude);
  const lng = Number(r.longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  const acc = Number(r.accuracy);
  const time = Number(r.time ?? r.timestamp);
  return {
    latitude: lat,
    longitude: lng,
    accuracy: Number.isFinite(acc) && acc >= 0 ? acc : null,
    timestamp: Number.isFinite(time) && time > 0 ? time : Date.now(),
  };
}

/** Pure: only same-site paths from an FCM payload may be navigated to. */
export function safeNativeUrl(url: unknown, fallback = "/"): string {
  if (typeof url !== "string") return fallback;
  if (!url.startsWith("/") || url.startsWith("//")) return fallback;
  return url;
}

let watcherId: string | null = null;

/** Start background location (rider). Foreground-service notification
 * is mandatory on Android; copy is plain and honest. */
export async function startBackgroundLocation(
  onFix: (fix: NativeFix) => void,
): Promise<NativeResult<string>> {
  if (!isNativeApp()) return { ok: false, reason: "web" };
  try {
    if (watcherId) return { ok: true, value: watcherId as string };
    watcherId = await BackgroundGeolocation.addWatcher(
      {
        backgroundMessage: "YenkoPa is sharing your location while you are online.",
        backgroundTitle: "YenkoPa rider location",
        requestPermissions: true,
        stale: false,
        distanceFilter: 15,
      },
      (location, error) => {
        if (error) return;
        const fix = toNativeFix(location);
        if (fix) onFix(fix);
      },
    );
    return { ok: true, value: watcherId as string };
  } catch {
    return { ok: false, reason: "error" };
  }
}

export async function stopBackgroundLocation(): Promise<void> {
  if (!isNativeApp() || !watcherId) return;
  try {
    await BackgroundGeolocation.removeWatcher({ id: watcherId });
  } catch { /* already stopped */ }
  watcherId = null;
}

/** Register for FCM. Without google-services.json the native side
 * errors — reported as not-configured, never as success. */
export async function registerNativePush(
  onToken: (token: string) => void,
  onTap: (path: string) => void,
): Promise<NativeResult<true>> {
  if (!isNativeApp()) return { ok: false, reason: "web" };
  try {
    const { PushNotifications } = await import("@capacitor/push-notifications");
    const perm = await PushNotifications.requestPermissions();
    if (perm.receive !== "granted") return { ok: false, reason: "denied" };
    await PushNotifications.addListener("registration", (t) => onToken(t.value));
    await PushNotifications.addListener("pushNotificationActionPerformed", (a) => {
      onTap(safeNativeUrl(a.notification.data?.url));
    });
    await PushNotifications.register();
    return { ok: true, value: true };
  } catch {
    return { ok: false, reason: "not-configured" };
  }
}

/** localStorage keys for the native opt-in. The device-token key is
 * also read by api/client.ts logout (revoke before session ends);
 * keep the literal in sync. */
export const DEVICE_TOKEN_STORAGE_KEY = "yenkopa.device_token";
export const NATIVE_OPT_IN_STORAGE_KEY = "yenkopa.native_opt_in";

export type NativeOptInState =
  | "web"            // not the native app: render nothing
  | "checking"
  | "not-configured" // backend FCM env unset (fail-closed)
  | "denied"         // notification permission refused
  | "off"            // available, rider has not opted in
  | "on"             // opted in, token registered with backend
  | "error";

/** Pure: derive the opt-in card state from observed facts. */
export function deriveNativeOptInState(input: {
  native: boolean;
  fcmConfigured: boolean | null;
  optedIn: boolean;
  permissionDenied: boolean;
}): NativeOptInState {
  if (!input.native) return "web";
  if (input.fcmConfigured === null) return "checking";
  if (!input.fcmConfigured) return "not-configured";
  if (input.permissionDenied) return "denied";
  return input.optedIn ? "on" : "off";
}

/** Pure: background GPS runs only for an opted-in rider who is
 * online or on an active job — never otherwise. */
export function shouldRunBackgroundLocation(input: {
  native: boolean;
  optedIn: boolean;
  active: boolean;
}): boolean {
  return input.native && input.optedIn && input.active;
}
