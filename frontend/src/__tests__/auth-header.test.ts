import { describe, expect, it } from "vitest";
import { formatAccountLabel, isSessionExpired } from "../lib/auth";
import { bookingErrorStep } from "../lib/validation";

describe("header account label", () => {
  it("formats Ghana E.164 as local number", () => {
    expect(formatAccountLabel("+233598597540")).toBe("059 859 7540");
  });
  it("falls back to Account without a phone", () => {
    expect(formatAccountLabel(null)).toBe("Account");
    expect(formatAccountLabel(undefined)).toBe("Account");
  });
  it("only auth rejections expire the session", () => {
    expect(isSessionExpired(401)).toBe(true);
    expect(isSessionExpired(403)).toBe(false); // permission, not expiry
    expect(isSessionExpired(0)).toBe(false); // network / cold start
    expect(isSessionExpired(500)).toBe(false);
    expect(isSessionExpired(undefined)).toBe(false);
  });
});

describe("bookingErrorStep", () => {
  it("jumps to earliest step holding an error", () => {
    expect(bookingErrorStep({ codAmount: "x", senderPhone: "y" })).toBe(0);
    expect(bookingErrorStep({ codAmount: "x", recipientName: "y" })).toBe(1);
    expect(bookingErrorStep({ prohibitedAttested: "x" })).toBe(2);
    expect(bookingErrorStep({ codAmount: "x" })).toBe(3);
    expect(bookingErrorStep({})).toBe(3);
  });
});
