import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import {
  derivePushState, isValidVapidPublicKey, pushCopy, pushSupported,
  subscriptionPayload, urlBase64ToUint8Array,
  type PushAudience, type PushOptInState,
} from "../lib/webpush";

/**
 * Web Push opt-in card (rider offers / sender assigned+delivered).
 *
 * Honest states: unsupported browser, backend not configured yet
 * (VAPID env unset), permission denied, subscribed, unsubscribed.
 * Permission is only requested from the button tap, never on mount.
 * On mount an existing granted subscription is re-saved to the
 * backend, which heals user switches on a shared device and
 * pushsubscriptionchange rotations.
 */
export default function PushOptIn({ audience }: { audience: PushAudience }) {
  const copy = pushCopy(audience);
  const [state, setState] = useState<PushOptInState>("checking");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const supported = typeof window !== "undefined" && pushSupported({
    hasServiceWorker: "serviceWorker" in navigator,
    hasPushManager: "PushManager" in window,
    hasNotification: "Notification" in window,
    isSecureContext: window.isSecureContext,
  });

  const refresh = useCallback(async () => {
    if (!supported) { setState("unsupported"); return; }
    try {
      const config = await api.getPushConfig();
      const configured = config.enabled && isValidVapidPublicKey(config.public_key);
      let hasSubscription = false;
      if (configured && Notification.permission === "granted") {
        const registration = await navigator.serviceWorker.getRegistration();
        const sub = await registration?.pushManager.getSubscription();
        const payload = subscriptionPayload(sub?.toJSON() ?? null);
        if (payload) {
          hasSubscription = true;
          // Heal backend state for this signed-in user/device.
          await api.savePushSubscription(payload).catch(() => undefined);
        }
      }
      setState(derivePushState({
        supported, configured,
        permission: Notification.permission, hasSubscription,
      }));
    } catch {
      setState("error");
      setMessage("Could not check notification settings. Try again shortly.");
    }
  }, [supported]);

  useEffect(() => { void refresh(); }, [refresh]);

  async function enable() {
    setBusy(true); setMessage("");
    try {
      const config = await api.getPushConfig();
      if (!config.enabled || !isValidVapidPublicKey(config.public_key)) {
        setState("not-configured");
        return;
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setState(permission === "denied" ? "denied" : "unsubscribed");
        if (permission === "denied")
          setMessage("Notifications are blocked for YenkoPa in this "
            + "browser. Allow them in site settings, then try again.");
        return;
      }
      const registration = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const applicationServerKey = urlBase64ToUint8Array(config.public_key!);
      let sub = await registration.pushManager.getSubscription();
      if (sub) {
        // A subscription made under an old VAPID key can never receive
        // from the current key: replace it instead of saving a dead row.
        const existingKey = sub.options.applicationServerKey;
        const sameKey = existingKey !== null
          && new Uint8Array(existingKey).length === applicationServerKey.length
          && new Uint8Array(existingKey)
            .every((byte, i) => byte === applicationServerKey[i]);
        if (!sameKey) { await sub.unsubscribe(); sub = null; }
      }
      let createdHere = false;
      if (!sub) {
        sub = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: applicationServerKey.buffer as ArrayBuffer,
        });
        createdHere = true;
      }
      const payload = subscriptionPayload(sub.toJSON());
      if (!payload) throw new Error("Browser returned an incomplete subscription.");
      try {
        await api.savePushSubscription(payload);
      } catch (error) {
        // Do not leave a browser subscription the backend never stored.
        if (createdHere) await sub.unsubscribe().catch(() => undefined);
        throw error;
      }
      setState("subscribed");
      setMessage("Notifications are on for this device.");
    } catch (error) {
      setState("error");
      setMessage(error instanceof Error
        ? error.message : "Could not turn notifications on.");
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    setBusy(true); setMessage("");
    try {
      const registration = await navigator.serviceWorker.getRegistration();
      const sub = await registration?.pushManager.getSubscription();
      if (sub) {
        await api.deletePushSubscription(sub.endpoint);
        await sub.unsubscribe();
      }
      setState("unsubscribed");
      setMessage("Notifications are off for this device.");
    } catch (error) {
      setState("error");
      setMessage(error instanceof Error
        ? error.message : "Could not turn notifications off.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-live="polite">
      <h2>{copy.title}</h2>
      <p className="hint">{copy.blurb}</p>
      {state === "checking" && <p className="hint">Checking this device…</p>}
      {state === "unsupported" && (
        <p className="hint">
          This browser cannot receive YenkoPa notifications. On iPhone,
          add YenkoPa to your Home Screen first, then open it from there.
          SMS updates still work as before.
        </p>)}
      {state === "not-configured" && (
        <p className="hint">
          Push notifications are not switched on yet. SMS updates still
          work as before — check back here soon.
        </p>)}
      {state === "denied" && (
        <p className="hint">
          Notifications are blocked for YenkoPa in this browser. Allow
          them in site settings, then reload this page.
        </p>)}
      {(state === "unsubscribed" || state === "error") && (
        <button className="btn" disabled={busy} onClick={() => void enable()}>
          {busy ? "Turning on…" : copy.enableLabel}
        </button>)}
      {state === "subscribed" && (
        <div className="row">
          <strong>On for this device</strong>
          <button className="btn ghost" disabled={busy}
            onClick={() => void disable()}>
            {busy ? "Turning off…" : "Turn off"}
          </button>
        </div>)}
      {message && <p className="hint" role="status">{message}</p>}
    </section>
  );
}
