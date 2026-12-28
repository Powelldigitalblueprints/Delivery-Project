import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  clearSession, createLiveApi, getAccessToken, getRefreshToken, hasSession,
} from "../api/client";
import { safeReturnPath } from "../lib/auth";
import { parseTrackingInput } from "../lib/guestTracking";

const src = (rel: string) =>
  readFileSync(new URL(rel, import.meta.url), "utf8");

function stubStorage() {
  const store = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v); },
    removeItem: (k: string) => { store.delete(k); },
  });
  return store;
}
const jsonRes = (status: number, body: unknown) => ({
  ok: status >= 200 && status < 300, status,
  json: async () => body,
});
const pair = (n: number) => ({
  access_token: `access-${n}`, refresh_token: `refresh-${n}-`.padEnd(40, "x"),
  token_type: "bearer",
  access_expires_at: new Date(Date.now() + 900e3).toISOString(),
  refresh_expires_at: new Date(Date.now() + 30 * 86400e3).toISOString(),
});

describe("session refresh (P1)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("login stores the refresh token, not just the access token", async () => {
    stubStorage();
    vi.stubGlobal("fetch", vi.fn(async () => jsonRes(200, pair(1))));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    expect(getAccessToken()).toBe("access-1");
    expect(getRefreshToken()).toBe(pair(1).refresh_token);
    expect(hasSession()).toBe(true);
  });

  it("401 renews once from the refresh token and replays the request", async () => {
    stubStorage();
    const calls: Array<{ url: string; auth?: string }> = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, auth: (init?.headers as any)?.Authorization });
      if (url.endsWith("/auth/login")) return jsonRes(200, pair(1));
      if (url.endsWith("/auth/refresh")) return jsonRes(200, pair(2));
      return calls.filter((c) => c.url.endsWith("/auth/me")).length === 1
        ? jsonRes(401, { detail: "expired" })
        : jsonRes(200, { id: "u1" });
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    await expect(api.me()).resolves.toMatchObject({ id: "u1" });
    expect(calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(1);
    const meCalls = calls.filter((c) => c.url.endsWith("/auth/me"));
    expect(meCalls.map((c) => c.auth)).toEqual(
      ["Bearer access-1", "Bearer access-2"]);
    // Rotated pair replaces the old one.
    expect(getRefreshToken()).toBe(pair(2).refresh_token);
  });

  it("concurrent 401s share a single refresh (rotation-safe)", async () => {
    stubStorage();
    let refreshes = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/login")) return jsonRes(200, pair(1));
      if (url.endsWith("/auth/refresh")) {
        refreshes++;
        await new Promise((r) => setTimeout(r, 20));
        return jsonRes(200, pair(2));
      }
      const auth = (init?.headers as any)?.Authorization;
      return auth === "Bearer access-2"
        ? jsonRes(200, { id: "u1" }) : jsonRes(401, { detail: "expired" });
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    const results = await Promise.all([api.me(), api.me(), api.me()]);
    expect(results).toHaveLength(3);
    expect(refreshes).toBe(1);
  });

  it("rejected refresh token ends the session and does not replay", async () => {
    stubStorage();
    let meCalls = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/auth/login")) return jsonRes(200, pair(1));
      if (url.endsWith("/auth/refresh"))
        return jsonRes(401, { detail: "Invalid or expired refresh token" });
      meCalls++;
      return jsonRes(401, { detail: "expired" });
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(meCalls).toBe(1);
    expect(hasSession()).toBe(false);
    expect(getRefreshToken()).toBeNull();
  });

  it("network failure during refresh keeps the stored session", async () => {
    stubStorage();
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/auth/login")) return jsonRes(200, pair(1));
      if (url.endsWith("/auth/refresh")) throw new Error("offline");
      return jsonRes(401, { detail: "expired" });
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(hasSession()).toBe(true); // retry when back online
  });

  it("bad login credentials never trigger a refresh or clear a session", async () => {
    stubStorage();
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      return url.endsWith("/auth/login") && urls.length > 1
        ? jsonRes(401, { detail: "Invalid phone number or password" })
        : jsonRes(200, pair(1));
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    await expect(api.login("+233240000000", "wrong"))
      .rejects.toMatchObject({ status: 401 });
    expect(urls.some((u) => u.endsWith("/auth/refresh"))).toBe(false);
    expect(hasSession()).toBe(true);
  });

  it("logout revokes server-side and clears tokens even if it fails", async () => {
    stubStorage();
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      if (url.endsWith("/auth/login")) return jsonRes(200, pair(1));
      throw new Error("offline");
    }));
    const api = createLiveApi("https://api.example/api/v1");
    await api.login("+233240000000", "password-password");
    await expect(api.logout()).rejects.toMatchObject({ status: 0 });
    expect(urls.some((u) => u.endsWith("/auth/logout"))).toBe(true);
    expect(hasSession()).toBe(false);
    clearSession();
  });
});

describe("guest tracking entry (P1)", () => {
  const token = "AbC_123-xyz".padEnd(43, "q");
  it("accepts a bare token", () => {
    expect(parseTrackingInput(`  ${token} `))
      .toEqual({ ok: true, token, path: `/t/${token}` });
  });
  it("extracts the token from /t/ and /track/ links", () => {
    expect(parseTrackingInput(`https://yenkopa.com/t/${token}`))
      .toMatchObject({ ok: true, token });
    expect(parseTrackingInput(`https://yenkopa.com/track/${token}?x=1`))
      .toMatchObject({ ok: true, token });
  });
  it("rejects an order reference with an explanation, not a 404", () => {
    const r = parseTrackingInput("PD-ABC123");
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain("order reference");
  });
  it("rejects empty and malformed input", () => {
    expect(parseTrackingInput("").ok).toBe(false);
    expect(parseTrackingInput("not a link!!").ok).toBe(false);
  });
});

describe("route gating + return path (P1)", () => {
  it("only same-site return paths are honoured", () => {
    expect(safeReturnPath("/merchant")).toBe("/merchant");
    expect(safeReturnPath("/rider?tab=profile")).toBe("/rider?tab=profile");
    expect(safeReturnPath("//evil.example")).toBe("/book");
    expect(safeReturnPath("https://evil.example")).toBe("/book");
    expect(safeReturnPath("/auth")).toBe("/book");
    expect(safeReturnPath(undefined)).toBe("/book");
  });
  it("rider and merchant are gated; guest tracking is public", () => {
    const app = src("../App.tsx");
    // P3: both pages are lazy chunks behind Suspense, still gated.
    expect(app).toContain(
      '<Route path="/merchant" element={<RequireAuth><Suspense');
    expect(app).toContain("<MerchantPage /></Suspense></RequireAuth>} />");
    expect(app).toContain(
      '<Route path="/rider" element={<RequireAuth><Suspense');
    expect(app).toContain("<RiderPage /></Suspense></RequireAuth>} />");
    expect(app).toContain('<Route path="/track" element={<TrackEntryPage />} />');
    expect(app).toContain('path="/track/:token"');
    // Homepage Track goes to the guest entry, not signed-in orders.
    expect(app).not.toContain('to="/orders">Track a Delivery');
    expect(app.match(/to="\/track">Track a Delivery/g)).toHaveLength(2);
  });
  it("sign-in copy matches the phone + password flow", () => {
    const auth = src("../pages/AuthPage.tsx");
    expect(auth).toContain(
      'login: "Sign in with your phone number and password."');
    expect(auth).toContain("Forgot your password?");
    expect(auth).toContain("requestPasswordReset");
    expect(auth).toContain("confirmPasswordReset");
    expect(auth).toContain("nav(returnTo)");
  });
});
