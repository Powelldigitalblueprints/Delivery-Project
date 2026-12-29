import { describe, expect, it } from "vitest";
import { isNativeApp, safeNativeUrl, toNativeFix } from "./native";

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
