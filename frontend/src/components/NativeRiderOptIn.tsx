import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import {
  DEVICE_TOKEN_STORAGE_KEY, NATIVE_OPT_IN_STORAGE_KEY,
  deriveNativeOptInState, isNativeApp, registerNativePush,
  shouldRunBackgroundLocation, startBackgroundLocation,
  stopBackgroundLocation, type NativeFix,
} from "../lib/native";

/**
 * Native (Android app) rider opt-in: FCM offer alerts + background
 * GPS while online / on a job. Rendered only inside the Capacitor
 * app — on web/PWA this returns null and PushOptIn is used instead,
 * so web behaviour is unchanged.
 *
 * Honest states: backend FCM not configured yet (fail-closed),
 * permission denied, off, on. The background watcher runs only
 * while opted in AND active (online or on a job); fixes go through
 * the same rider location endpoint as the web heartbeat.
 */
export default function NativeRiderOptIn({
  active, optedIn, onOptedInChange, onFix,
}: {
  active: boolean;
  optedIn: boolean;
  onOptedInChange: (value: boolean) => void;
  onFix: (fix: NativeFix) => void;
}) {
  const navigate = useNavigate();
  const native = isNativeApp();
  const [fcmConfigured, setFcmConfigured] = useState<boolean | null>(null);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [watching, setWatching] = useState(false);
  const onFixRef = useRef(onFix);
  onFixRef.current = onFix;

  useEffect(() => {
    if (!native) return;
    let stop = false;
    api.getPushConfig()
      .then((config) => { if (!stop) setFcmConfigured(Boolean(config.fcm_enabled)); })
      .catch(() => { if (!stop) setFcmConfigured(false); });
    return () => { stop = true; };
  }, [native]);

  const saveToken = useCallback(async (token: string) => {
    await api.saveDeviceToken(token, "android");
    localStorage.setItem(DEVICE_TOKEN_STORAGE_KEY, token);
    localStorage.setItem(NATIVE_OPT_IN_STORAGE_KEY, "1");
    onOptedInChange(true);
    setMessage("Offer alerts are on for this phone.");
  }, [onOptedInChange]);

  const register = useCallback(async (): Promise<boolean> => {
    const result = await registerNativePush(
      (token) => { void saveToken(token).catch(() =>
        setMessage("Could not save this phone for alerts. Try again shortly.")); },
      (path) => navigate(path),
    );
    if (!result.ok) {
      if (result.reason === "denied") setDenied(true);
      if (result.reason === "not-configured") setFcmConfigured(false);
      return false;
    }
    return true;
  }, [navigate, saveToken]);

  /* Heal token rotation / user switch on mount when already opted
   * in (permission already granted, so no prompt). */
  const healedRef = useRef(false);
  useEffect(() => {
    if (!native || !optedIn || fcmConfigured !== true || healedRef.current)
      return;
    healedRef.current = true;
    void register();
  }, [native, optedIn, fcmConfigured, register]);

  /* Background GPS: only opted-in + online/on-job. */
  useEffect(() => {
    if (!shouldRunBackgroundLocation({ native, optedIn, active })) {
      void stopBackgroundLocation();
      setWatching(false);
      return;
    }
    let stop = false;
    void startBackgroundLocation((fix) => onFixRef.current(fix))
      .then((result) => {
        if (stop) return;
        setWatching(result.ok);
        if (!result.ok)
          setMessage("Background location could not start. Keep the app "
            + "open while online, or check location permission.");
      });
    return () => { stop = true; void stopBackgroundLocation(); };
  }, [native, optedIn, active]);

  if (!native) return null;

  const state = deriveNativeOptInState({
    native, fcmConfigured, optedIn, permissionDenied: denied,
  });

  async function enable() {
    setBusy(true); setMessage(""); setDenied(false);
    try {
      const config = await api.getPushConfig();
      if (!config.fcm_enabled) { setFcmConfigured(false); return; }
      setFcmConfigured(true);
      if (await register())
        setMessage("Waiting for this phone to register for alerts…");
    } catch {
      setMessage("Could not turn alerts on. Try again shortly.");
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    setBusy(true); setMessage("");
    try {
      await stopBackgroundLocation();
      setWatching(false);
      const token = localStorage.getItem(DEVICE_TOKEN_STORAGE_KEY);
      if (token) await api.deleteDeviceToken(token).catch(() => undefined);
      localStorage.removeItem(DEVICE_TOKEN_STORAGE_KEY);
      localStorage.removeItem(NATIVE_OPT_IN_STORAGE_KEY);
      onOptedInChange(false);
      setMessage("Offer alerts and background location are off.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-live="polite">
      <h2>Offer alerts &amp; background location</h2>
      <p className="hint">
        Get delivery-offer alerts on this phone and share your location
        in the background while you are online or on a job, so offers
        can reach you with the screen off.
      </p>
      {state === "checking" && <p className="hint">Checking this phone…</p>}
      {state === "not-configured" && (
        <p className="hint">
          App alerts are not switched on yet. Keep the app open while
          online — SMS updates still work as before.
        </p>)}
      {state === "denied" && (
        <p className="hint">
          Notifications are blocked for YenkoPa on this phone. Allow
          them in Android app settings, then try again.
        </p>)}
      {(state === "off" || state === "denied") && (
        <button className="btn" disabled={busy} onClick={() => void enable()}>
          {busy ? "Turning on…" : "Turn on offer alerts"}
        </button>)}
      {state === "on" && (
        <div className="row">
          <strong>
            On for this phone
            {active
              ? watching
                ? " — background location running"
                : " — background location starting…"
              : " — background location starts when you go online"}
          </strong>
          <button className="btn ghost" disabled={busy}
            onClick={() => void disable()}>
            {busy ? "Turning off…" : "Turn off"}
          </button>
        </div>)}
      {message && <p className="hint" role="status">{message}</p>}
    </section>
  );
}
