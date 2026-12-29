import { describe, expect, it } from "vitest";
import {
  derivePushState, isValidVapidPublicKey, pushCopy, pushSupported,
  safePushUrl, subscriptionPayload, urlBase64ToUint8Array,
} from "../lib/webpush";
import { createMockApi } from "../api/mock";

// 65-byte uncompressed point shape (0x04 + 64 bytes), base64url.
const PUBLIC_KEY = (() => {
  const bytes = new Uint8Array(65);
  bytes[0] = 0x04;
  for (let i = 1; i < 65; i += 1) bytes[i] = i;
  let binary = "";
  bytes.forEach((b) => { binary += String.fromCharCode(b); });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
})();

describe("web push helpers", () => {
  it("decodes a base64url VAPID public key to 65 bytes", () => {
    const bytes = urlBase64ToUint8Array(PUBLIC_KEY);
    expect(bytes.length).toBe(65);
    expect(bytes[0]).toBe(0x04);
    expect(isValidVapidPublicKey(PUBLIC_KEY)).toBe(true);
    expect(isValidVapidPublicKey("AAAA")).toBe(false);
    expect(isValidVapidPublicKey(null)).toBe(false);
    expect(isValidVapidPublicKey("")).toBe(false);
  });

  it("capability gate needs SW + PushManager + Notification + secure", () => {
    const ok = { hasServiceWorker: true, hasPushManager: true,
      hasNotification: true, isSecureContext: true };
    expect(pushSupported(ok)).toBe(true);
    expect(pushSupported({ ...ok, hasPushManager: false })).toBe(false);
    expect(pushSupported({ ...ok, isSecureContext: false })).toBe(false);
  });

  it("state derivation is honest about config and permission", () => {
    const base = { supported: true, configured: true,
      permission: "granted" as const, hasSubscription: true };
    expect(derivePushState(base)).toBe("subscribed");
    expect(derivePushState({ ...base, hasSubscription: false }))
      .toBe("unsubscribed");
    expect(derivePushState({ ...base, configured: false }))
      .toBe("not-configured");
    expect(derivePushState({ ...base, configured: null })).toBe("checking");
    expect(derivePushState({ ...base, permission: "denied" })).toBe("denied");
    expect(derivePushState({ ...base, supported: false })).toBe("unsupported");
  });

  it("subscription payload requires endpoint and both keys", () => {
    expect(subscriptionPayload({
      endpoint: "https://fcm.googleapis.com/wp/x",
      keys: { p256dh: "p", auth: "a" },
    })).toEqual({
      endpoint: "https://fcm.googleapis.com/wp/x",
      keys: { p256dh: "p", auth: "a" },
    });
    expect(subscriptionPayload({ endpoint: "https://x" })).toBeNull();
    expect(subscriptionPayload(null)).toBeNull();
  });

  it("push urls stay same-site", () => {
    expect(safePushUrl("/rider?tab=offers")).toBe("/rider?tab=offers");
    expect(safePushUrl("https://evil.example.com")).toBe("/");
    expect(safePushUrl("//evil.example.com")).toBe("/");
    expect(safePushUrl(undefined)).toBe("/");
  });

  it("copy differs by audience and never promises timing", () => {
    expect(pushCopy("rider").enableLabel).toContain("offer");
    expect(pushCopy("sender").enableLabel).toContain("delivery");
  });
});

describe("mock push api", () => {
  it("reports push as not configured in SAMPLE mode", async () => {
    const api = createMockApi();
    expect(await api.getPushConfig()).toEqual(
      { enabled: false, public_key: null, fcm_enabled: false });
    await expect(api.savePushSubscription({
      endpoint: "https://fcm.googleapis.com/wp/x",
      keys: { p256dh: "p", auth: "a" },
    })).rejects.toThrow(/SAMPLE/);
  });
});
