import { describe, expect, it } from "vitest";
import {
  pageTitleForPath, shouldUseMocks, supportContact, telHref, TRUST_LINKS,
  whatsappHref,
} from "../lib/trust";
import { PRICING } from "../lib/pricing";

describe("mock mode fail-closed (P1 PR-D)", () => {
  it("mocks only on dev + explicit true", () => {
    expect(shouldUseMocks("true", true)).toBe(true);
    expect(shouldUseMocks("true", false)).toBe(false); // production build
    expect(shouldUseMocks(undefined, true)).toBe(false); // var missing
    expect(shouldUseMocks(undefined, false)).toBe(false);
    expect(shouldUseMocks("false", true)).toBe(false);
    expect(shouldUseMocks("1", true)).toBe(false);
    expect(shouldUseMocks("TRUE", true)).toBe(false);
    expect(shouldUseMocks("", true)).toBe(false);
  });
});

describe("support contact from config only", () => {
  it("unconfigured when env unset/blank — nothing invented", () => {
    expect(supportContact({}).configured).toBe(false);
    expect(supportContact({ VITE_SUPPORT_PHONE: "  " }).configured).toBe(false);
  });
  it("configured channels pass through trimmed", () => {
    const c = supportContact({
      VITE_SUPPORT_PHONE: " +233 20 000 0000 ",
      VITE_SUPPORT_EMAIL: "help@example.com",
    });
    expect(c.configured).toBe(true);
    expect(c.phone).toBe("+233 20 000 0000");
    expect(c.whatsapp).toBeNull();
    expect(telHref(c.phone!)).toBe("tel:+233200000000");
    expect(whatsappHref("+233 20 000 0000")).toBe("https://wa.me/233200000000");
  });
});

describe("per-page titles + trust links", () => {
  it("known routes get their titles", () => {
    expect(pageTitleForPath("/")).toContain("YENKOPA");
    expect(pageTitleForPath("/book")).toContain("Book");
    expect(pageTitleForPath("/support")).toContain("Support");
    expect(pageTitleForPath("/terms")).toContain("Terms");
    expect(pageTitleForPath("/privacy")).toContain("Privacy");
    expect(pageTitleForPath("/refund")).toContain("Refunds");
    expect(pageTitleForPath("/orders/abc/track")).toContain("Track");
    expect(pageTitleForPath("/t/xyz")).toContain("Track");
  });
  it("unknown routes get the 404 title", () => {
    expect(pageTitleForPath("/nope")).toContain("not found");
    expect(pageTitleForPath("/terms/extra")).toContain("not found");
  });
  it("footer links cover the four trust pages", () => {
    expect(TRUST_LINKS.map((l) => l.to)).toEqual(
      ["/support", "/terms", "/privacy", "/refund"]);
  });
});

describe("policy numbers the trust pages state (drift guard)", () => {
  it("fares, COD caps, cover, cancel/wait match settled policy", () => {
    expect(PRICING.baseFarePesewas).toBe(1000); // GH₵10
    expect(PRICING.perKmPesewas).toBe(200); // GH₵2/km
    expect(PRICING.minimumFarePesewas).toBe(1600); // min GH₵16
    expect(PRICING.codCashMaxPesewas).toBe(50000);
    expect(PRICING.codMomoMaxPesewas).toBe(200000);
    expect(PRICING.includedCoverPesewas).toBe(25000);
    expect(PRICING.protectedMaxDeclaredPesewas).toBe(200000);
    expect(PRICING.protectionRateBps).toBe(300); // 3%
    expect(PRICING.cancelFeeEnRoutePesewas).toBe(800);
    expect(PRICING.waitFreeMinutes).toBe(5);
    expect(PRICING.waitPerMinutePesewas).toBe(40);
    expect(PRICING.waitCapPesewas).toBe(800);
  });
});
