/**
 * YenkoPa quote math — mirrors backend `app/modules/courier/pricing.py`
 * and `app/modules/money/config.py` on main (aggressive fare set, D1–D4, D9).
 * All money is integer pesewas. The backend quote is authoritative; this
 * module powers the mock API and the instant on-screen estimate, and must
 * never drift from the backend formulas (unit-tested).
 */
export const PRICING = {
  baseFarePesewas: 1000, // GH₵10
  perKmPesewas: 200, // GH₵2/km
  minimumFarePesewas: 1600, // GH₵16
  riderSharePercent: 85,
  riderMinimumPesewas: 1400, // GH₵14
  roadFactor: 1.3, // haversine x 1.3 (D8)
  quoteTtlSeconds: 600,
  cancelFeeEnRoutePesewas: 800, // GH₵8 (D2)
  waitFreeMinutes: 5,
  waitPerMinutePesewas: 40,
  waitCapPesewas: 800,
  codCashFeePesewas: 200, // GH₵2 flat, cash COD only (D9)
  codCashMaxPesewas: 50000, // GH₵500/order
  codMomoMaxPesewas: 200000, // GH₵2,000/order
  /** COD-MoMo collection fee borne by the SENDER (F-D4, stated at booking).
   *  NOTE: backend currently returns cod_fee_pesewas=0 for COD_MOMO and does
   *  not add this to total_collectable — F5 must reconcile before live. */
  codMomoFeeRate: 0.0195,
  includedCoverPesewas: 25000, // GH₵250 included (D4)
  maxDeclaredPesewas: 50000, // GH₵500 unprotected acceptance cap
  protectedMaxDeclaredPesewas: 200000, // GH₵2,000 with protection
  protectionRateBps: 300, // 3%
  protectionMinPesewas: 500, // GH₵5 minimum
  etaSpeedKmh: 25,
} as const;

export interface LatLng { latitude: number; longitude: number }

export function haversineM(a: LatLng, b: LatLng): number {
  const R = 6_371_000;
  const phi1 = (a.latitude * Math.PI) / 180;
  const phi2 = (b.latitude * Math.PI) / 180;
  const dPhi = ((b.latitude - a.latitude) * Math.PI) / 180;
  const dLambda = ((b.longitude - a.longitude) * Math.PI) / 180;
  const h = Math.sin(dPhi / 2) ** 2 + Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
  return Math.round(2 * R * Math.asin(Math.min(1, Math.sqrt(h))));
}

export function roadDistanceM(a: LatLng, b: LatLng): { straightLineM: number; distanceM: number } {
  const straightLineM = haversineM(a, b);
  return { straightLineM, distanceM: Math.round(straightLineM * PRICING.roadFactor) };
}

const roundHalfUp = (n: number) => Math.floor(n + 0.5);

export function deliveryFeePesewas(distanceM: number): number {
  if (distanceM < 0) throw new Error("distanceM cannot be negative");
  const fare = PRICING.baseFarePesewas + (PRICING.perKmPesewas * distanceM) / 1000;
  return Math.max(PRICING.minimumFarePesewas, roundHalfUp(fare)); // no surge (D6)
}

export function riderEarningsPesewas(feePesewas: number): number {
  return Math.max(PRICING.riderMinimumPesewas, roundHalfUp((feePesewas * PRICING.riderSharePercent) / 100));
}

export function protectionFeePesewas(declaredValuePesewas: number): number {
  const raw = Math.ceil((declaredValuePesewas * PRICING.protectionRateBps) / 10000);
  return Math.max(PRICING.protectionMinPesewas, raw);
}

export function coverCapPesewas(declaredValuePesewas: number, protectionSelected: boolean): number {
  return protectionSelected
    ? Math.min(declaredValuePesewas, PRICING.protectedMaxDeclaredPesewas)
    : Math.min(declaredValuePesewas, PRICING.includedCoverPesewas);
}

export type PaymentMethod = "MOMO_PREPAID" | "COD_CASH" | "COD_MOMO";
export type DeliveryFeePayer = "SENDER" | "RECIPIENT";

export interface QuoteBreakdown {
  straightLineM: number;
  distanceM: number;
  deliveryFeePesewas: number;
  riderEarningsEstimatePesewas: number;
  codAmountPesewas: number;
  /** Backend cod_fee: GH₵2 for COD_CASH, else 0. */
  codFeePesewas: number;
  /** Sender-borne 1.95% COD-MoMo collection fee (display/settlement line,
   *  deliberately NOT inside totalCollectablePesewas — see note above). */
  codMomoSenderFeePesewas: number;
  protectionSelected: boolean;
  protectionFeePesewas: number;
  coverCapPesewas: number;
  /** What the rider collects at the door (backend formula). */
  totalCollectablePesewas: number;
  etaMinMinutes: number;
  etaMaxMinutes: number;
}

export function quoteBreakdown(input: {
  pickup: LatLng; dropoff: LatLng; paymentMethod: PaymentMethod;
  deliveryFeePayer: DeliveryFeePayer; codAmountPesewas: number;
  declaredValuePesewas: number; protectionSelected: boolean;
}): QuoteBreakdown {
  const { straightLineM, distanceM } = roadDistanceM(input.pickup, input.dropoff);
  const fee = deliveryFeePesewas(distanceM);
  const codFee = input.paymentMethod === "COD_CASH" ? PRICING.codCashFeePesewas : 0;
  const codMomoSenderFee = input.paymentMethod === "COD_MOMO"
    ? roundHalfUp(input.codAmountPesewas * PRICING.codMomoFeeRate) : 0;
  const protectionFee = input.protectionSelected ? protectionFeePesewas(input.declaredValuePesewas) : 0;
  const totalCollectable = input.codAmountPesewas +
    (input.deliveryFeePayer === "RECIPIENT" ? fee + codFee : 0);
  // Honest ETA range, never a fake-precise minute (plan §3): ride time at
  // 25 km/h + 10–25 min for assignment/pickup.
  const rideMinutes = (distanceM / 1000 / PRICING.etaSpeedKmh) * 60;
  return {
    straightLineM, distanceM, deliveryFeePesewas: fee,
    riderEarningsEstimatePesewas: riderEarningsPesewas(fee),
    codAmountPesewas: input.codAmountPesewas, codFeePesewas: codFee,
    codMomoSenderFeePesewas: codMomoSenderFee,
    protectionSelected: input.protectionSelected, protectionFeePesewas: protectionFee,
    coverCapPesewas: coverCapPesewas(input.declaredValuePesewas, input.protectionSelected),
    totalCollectablePesewas: totalCollectable,
    etaMinMinutes: Math.max(15, Math.round(rideMinutes + 10)),
    etaMaxMinutes: Math.max(25, Math.round(rideMinutes + 25)),
  };
}

export const ghs = (pesewas: number): string =>
  `GH₵${(pesewas / 100).toLocaleString("en-GH", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const pesewasFromGhs = (value: string): number => {
  const n = Number.parseFloat(value.replace(/[^0-9.]/g, ""));
  return Number.isFinite(n) && n > 0 ? roundHalfUp(n * 100) : 0;
};
