import { describe, expect, it } from "vitest";
import {
  coverCapPesewas, deliveryFeePesewas, haversineM, protectionFeePesewas,
  quoteBreakdown, riderEarningsPesewas, roadDistanceM,
} from "../lib/pricing";

const OSU = { latitude: 5.556, longitude: -0.182 };
const LABADI = { latitude: 5.564, longitude: -0.143 };

describe("quote math (backend parity: base GH₵10 + GH₵2/km, min GH₵16)", () => {
  it("floors short trips at the GH₵16 minimum", () => {
    expect(deliveryFeePesewas(0)).toBe(1600);
    expect(deliveryFeePesewas(3000)).toBe(1600); // 1000+600 = minimum exactly
  });
  it("prices 8 km at GH₵26 and 15 km at GH₵40 (plan worked examples)", () => {
    expect(deliveryFeePesewas(8000)).toBe(2600);
    expect(deliveryFeePesewas(15000)).toBe(4000);
  });
  it("rider gets 85% with GH₵14 minimum", () => {
    expect(riderEarningsPesewas(1600)).toBe(1400); // min binds (85% = 1360)
    expect(riderEarningsPesewas(2600)).toBe(2210);
  });
  it("haversine x 1.3 road factor: Osu -> Labadi", () => {
    const straight = haversineM(OSU, LABADI);
    expect(straight).toBeGreaterThan(4000);
    expect(straight).toBeLessThan(4600);
    const { distanceM } = roadDistanceM(OSU, LABADI);
    expect(distanceM).toBe(Math.round(straight * 1.3));
  });
  it("protection is 3% of declared, min GH₵5, rounded up", () => {
    expect(protectionFeePesewas(10000)).toBe(500); // GH₵100 -> min binds
    expect(protectionFeePesewas(100000)).toBe(3000); // GH₵1,000 -> GH₵30
    expect(coverCapPesewas(40000, false)).toBe(25000); // included cap
    expect(coverCapPesewas(40000, true)).toBe(40000);
  });
});

describe("payment breakdowns", () => {
  const base = { pickup: OSU, dropoff: LABADI, declaredValuePesewas: 0, protectionSelected: false };
  it("COD cash adds GH₵2 fee to door collection when recipient pays fee", () => {
    const q = quoteBreakdown({ ...base, paymentMethod: "COD_CASH",
      deliveryFeePayer: "RECIPIENT", codAmountPesewas: 15000 });
    expect(q.codFeePesewas).toBe(200);
    expect(q.totalCollectablePesewas).toBe(15000 + q.deliveryFeePesewas + 200);
    expect(q.codMomoSenderFeePesewas).toBe(0);
  });
  it("COD MoMo: sender bears 3.5%, kept out of door total", () => {
    const q = quoteBreakdown({ ...base, paymentMethod: "COD_MOMO",
      deliveryFeePayer: "RECIPIENT", codAmountPesewas: 15000 });
    expect(q.codFeePesewas).toBe(0);
    expect(q.codMomoSenderFeePesewas).toBe(Math.floor(q.totalCollectablePesewas * 0.035 + 0.5));
    expect(q.totalCollectablePesewas).toBe(15000 + q.deliveryFeePesewas);
  });
  it("prepaid collects nothing at the door; ETA is an honest range", () => {
    const q = quoteBreakdown({ ...base, paymentMethod: "MOMO_PREPAID",
      deliveryFeePayer: "SENDER", codAmountPesewas: 0 });
    expect(q.totalCollectablePesewas).toBe(0);
    expect(q.etaMaxMinutes).toBeGreaterThan(q.etaMinMinutes);
  });
});
