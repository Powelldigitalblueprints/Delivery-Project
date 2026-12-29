import { describe, expect, it } from "vitest";
import {
  deriveNativeOptInState, isNativeApp, safeNativeUrl,
  shouldRunBackgroundLocation, toNativeFix,
} from "./native";

describe("native bridge (web = fail-closed)", () => {
  it("is not native in the test/web environment", () => {
    expect(isNativeApp()).toBe(false);
  });
  it("normalises a valid fix", () => {
    expect(toNativeFix({ latitude: 5.6, longitude: -0.18, accuracy: 8, time: 123 }))
      .toEqual({ latitude: 5.6, longitude: -0.18, accuracy: 8, timestamp: 123 });
  });
  it("rejects out-of-range / malformed fixes", () => {
    expect(toNativeFix({ latitude: 91, longitude: 0 })).toBeNull();
    expect(toNativeFix({ latitude: "x", longitude: 0 })).toBeNull();
    expect(toNativeFix(null)).toBeNull();
  });
  it("only same-site push paths navigate", () => {
    expect(safeNativeUrl("/rider")).toBe("/rider");
    expect(safeNativeUrl("//evil.example")).toBe("/");
    expect(safeNativeUrl("https://evil.example")).toBe("/");
    expect(safeNativeUrl(undefined)).toBe("/");
  });
});

describe("native rider opt-in states", () => {
  const base = { native: true, fcmConfigured: true,
    optedIn: false, permissionDenied: false };
  it("web renders nothing (no web behaviour change)", () => {
    expect(deriveNativeOptInState({ ...base, native: false })).toBe("web");
  });
  it("checking until backend config is known", () => {
    expect(deriveNativeOptInState({ ...base, fcmConfigured: null }))
      .toBe("checking");
  });
  it("not-configured when backend FCM env is unset (fail-closed)", () => {
    expect(deriveNativeOptInState({ ...base, fcmConfigured: false }))
      .toBe("not-configured");
    expect(deriveNativeOptInState(
      { ...base, fcmConfigured: false, optedIn: true }))
      .toBe("not-configured");
  });
  it("denied, off and on", () => {
    expect(deriveNativeOptInState({ ...base, permissionDenied: true }))
      .toBe("denied");
    expect(deriveNativeOptInState(base)).toBe("off");
    expect(deriveNativeOptInState({ ...base, optedIn: true })).toBe("on");
  });
  it("background GPS only when native + opted in + active", () => {
    expect(shouldRunBackgroundLocation(
      { native: true, optedIn: true, active: true })).toBe(true);
    expect(shouldRunBackgroundLocation(
      { native: true, optedIn: true, active: false })).toBe(false);
    expect(shouldRunBackgroundLocation(
      { native: true, optedIn: false, active: true })).toBe(false);
    expect(shouldRunBackgroundLocation(
      { native: false, optedIn: true, active: true })).toBe(false);
  });
});
