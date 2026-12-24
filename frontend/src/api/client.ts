import type {
  CourierQuoteCreate, CourierQuoteResponse, TokenResponse, YenkoPaApi,
} from "./types";
import { quoteBreakdown } from "../lib/pricing";

const TOKEN_KEY = "yenkopa.access_token";
export const getAccessToken = () => localStorage.getItem(TOKEN_KEY);
export const setAccessToken = (t: string | null) =>
  t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

/** Live client: talks to VITE_API_BASE_URL (must include /api/v1). */
export function createLiveApi(baseUrl: string): YenkoPaApi {
  const base = baseUrl.replace(/\/$/, "");
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    const token = getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    Object.assign(headers, init.headers ?? {});
    let res: Response;
    try {
      res = await fetch(`${base}${path}`, { ...init, headers });
    } catch {
      throw new ApiError(0, "No connection. Check your network and try again — nothing was booked.");
    }
    if (!res.ok) {
      let detail = `Request failed (${res.status}).`;
      try {
        const body = await res.json();
        detail = typeof body?.detail === "string" ? body.detail
          : body?.detail?.detail ?? detail;
      } catch { /* keep default */ }
      throw new ApiError(res.status, detail);
    }
    return (await res.json()) as T;
  }
  const post = <T>(path: string, body: unknown, headers?: Record<string, string>) =>
    call<T>(path, { method: "POST", body: JSON.stringify(body), headers });

  return {
    mode: "live",
    register: (phone, password) => post("/auth/register", { phone, password }),
    verifyPhone: (phone, code) => post("/auth/verify-phone", { phone, code }),
    async login(phone, password) {
      const tokens = await post<TokenResponse>("/auth/login", { phone, password });
      setAccessToken(tokens.access_token);
      return tokens;
    },
    me: () => call("/auth/me"),
    async createQuote(payload: CourierQuoteCreate) {
      const quote = await post<CourierQuoteResponse>("/courier/quotes", payload);
      // Backend quote has no ETA / COD-MoMo sender fee yet: estimate locally
      // with the same formulas and label as estimate in the UI.
      const local = quoteBreakdown({
        pickup: payload.pickup, dropoff: payload.dropoff,
        paymentMethod: payload.payment_method,
        deliveryFeePayer: payload.delivery_fee_payer ?? "RECIPIENT",
        codAmountPesewas: payload.cod_amount_pesewas,
        declaredValuePesewas: payload.package.declared_value_pesewas,
        protectionSelected: payload.declared_value_protection,
      });
      return { ...quote, eta_min_minutes: local.etaMinMinutes,
        eta_max_minutes: local.etaMaxMinutes,
        cod_momo_sender_fee_pesewas: local.codMomoSenderFeePesewas };
    },
    confirmOrder: (quoteId, idempotencyKey) =>
      post("/courier/orders", { quote_id: quoteId }, { "Idempotency-Key": idempotencyKey }),
    listOrders: () => call("/courier/orders"),
    getTracking: (token) => call(`/track/${encodeURIComponent(token)}`),
    getSenderTracking: (orderId) =>
      call(`/courier/orders/${encodeURIComponent(orderId)}/tracking`),
    setAvailability: (isOnline) =>
      call("/riders/me/availability", { method: "PUT", body: JSON.stringify({ is_online: isOnline }) }),
    listOffers: () => call("/riders/me/offers"),
    respondToOffer: (offerId, accept) =>
      post(`/dispatch/offers/${offerId}/${accept ? "accept" : "decline"}`, accept ? {} : { reason: null }),
  };
}
