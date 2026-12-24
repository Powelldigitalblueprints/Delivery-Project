import type {
  CourierQuoteCreate, CourierQuoteResponse, TokenResponse, YenkoPaApi,
} from "./types";
import { quoteBreakdown } from "../lib/pricing";

const TOKEN_KEY = "yenkopa.access_token";
export const getAccessToken = () => localStorage.getItem(TOKEN_KEY);
export const setAccessToken = (t: string | null) =>
  t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);

export class ApiError extends Error {
  /** Stable backend machine code, e.g. CODE_LOCKED, OFFER_EXPIRED. */
  constructor(public status: number, message: string,
    public code: string | null = null) { super(message); }
}

export const newIdempotencyKey = (): string =>
  globalThis.crypto?.randomUUID?.()
  ?? `ykp-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;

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
      let code: string | null = null;
      try {
        const body = await res.json();
        detail = typeof body?.detail === "string" ? body.detail
          : body?.detail?.detail ?? detail;
        code = typeof body?.detail?.code === "string" ? body.detail.code : null;
      } catch { /* keep default */ }
      throw new ApiError(res.status, detail, code);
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
    /* F3 rider — real backend contracts (slices 1/4/5/7). */
    getRiderProfile: () => call("/riders/me"),
    applyAsRider: (payload) => post("/riders/me/apply", payload),
    listVehicles: () => call("/riders/me/vehicles"),
    addVehicle: (payload) => post("/riders/me/vehicles", payload),
    listDocuments: () => call("/riders/me/documents"),
    submitDocument: (payload) => post("/riders/me/documents", payload),
    postLocation: (latitude, longitude, accuracyM) =>
      post("/riders/me/location",
        { latitude, longitude, accuracy_m: accuracyM }),
    getJob: (taskId) => call(`/deliveries/${encodeURIComponent(taskId)}/job`),
    arrivePickup: (taskId) => post(`/deliveries/${taskId}/arrive-pickup`, {},
      { "Idempotency-Key": newIdempotencyKey() }),
    confirmPickup: (taskId, code) =>
      post(`/deliveries/${taskId}/confirm-pickup`, { code },
        { "Idempotency-Key": newIdempotencyKey() }),
    depart: (taskId) => post(`/deliveries/${taskId}/depart`, {},
      { "Idempotency-Key": newIdempotencyKey() }),
    arriveDropoff: (taskId) => post(`/deliveries/${taskId}/arrive-dropoff`, {},
      { "Idempotency-Key": newIdempotencyKey() }),
    completeDelivery: (taskId, payload) =>
      post(`/deliveries/${taskId}/complete`, payload,
        { "Idempotency-Key": newIdempotencyKey() }),
    unableToDeliver: (taskId, reason, contactAttempts) =>
      post(`/deliveries/${taskId}/unable-to-deliver`,
        { reason, contact_attempts: contactAttempts },
        { "Idempotency-Key": newIdempotencyKey() }),
    returnComplete: (taskId, code) =>
      post(`/deliveries/${taskId}/return-complete`, { code },
        { "Idempotency-Key": newIdempotencyKey() }),
    getEarnings: () => call("/riders/me/earnings"),
    recordRemittance: (amountPesewas, method, reference) =>
      post("/riders/me/cod-remittance",
        { amount_pesewas: amountPesewas, method, reference },
        { "Idempotency-Key": newIdempotencyKey() }),
    async getEarningsHistory() {
      // Flagged gap, not faked: backend earnings is totals-only.
      throw new ApiError(501,
        "Per-job earnings history is not available from the backend yet.",
        "EARNINGS_HISTORY_NOT_AVAILABLE");
    },
    async uploadProofPhoto() {
      // Flagged gap, not faked: no upload/presign endpoint exists;
      // complete/document payloads need a private storage_key.
      throw new ApiError(501,
        "Photo upload is not available yet — the backend needs a storage key from ops upload.",
        "PHOTO_UPLOAD_NOT_AVAILABLE");
    },

    /* F4 admin — real slice-8/money/claims contracts. Board + audit
       log have no backend read endpoint yet: flagged 501, not faked. */
    async getBoard() {
      throw new ApiError(501,
        "Live board is not available yet — backend has no admin task/dispatch/rider-location endpoint. Queues below are live.",
        "ADMIN_BOARD_NOT_AVAILABLE");
    },
    listAdminRiders: (status) =>
      call(`/admin/riders${status ? `?status=${encodeURIComponent(status)}` : ""}`),
    reviewRider: (id, action, reason) =>
      post(`/admin/riders/${id}/${action}`, { reason }),
    listLockedCodes: () => call("/admin/ops/locked-codes"),
    unlockCode: (orderId, codeType, reason) =>
      post(`/admin/ops/orders/${orderId}/unlock-code`,
        { code_type: codeType, reason }),
    forceTransition: (taskId, toStatus, reason, riderId) =>
      post(`/admin/ops/deliveries/${taskId}/force-transition`,
        { to_status: toStatus, reason, rider_id: riderId },
        { "Idempotency-Key": newIdempotencyKey() }),
    reassign: (taskId, riderId, reason, custodyNote) =>
      post(`/admin/ops/deliveries/${taskId}/reassign`,
        { rider_id: riderId, reason, custody_note: custodyNote }),
    listWithoutPin: (include) =>
      call(`/admin/ops/without-pin?include_dispositioned=${include}`),
    dispositionWithoutPin: (taskId, disposition, note) =>
      post(`/admin/ops/without-pin/${taskId}/disposition`,
        { disposition, note }),
    listContactReveals: () => call("/admin/ops/contact-reveals?limit=100"),
    listClaims: (status) =>
      call(`/admin/claims${status ? `?status=${encodeURIComponent(status)}` : ""}`),
    claimAction: (id, action, body) => post(`/admin/claims/${id}/${action}`, body),
    getReconciliation: () => call("/admin/money/reconciliation"),
    listCodCollections: () => call("/admin/money/cod-collections"),
    createPayoutBatch: (riderIds) =>
      post("/admin/money/payout-batches", { rider_ids: riderIds },
        { "Idempotency-Key": newIdempotencyKey() }),
    createRefund: (orderId, amountPesewas, reason) =>
      post("/admin/money/refunds",
        { order_id: orderId, amount_pesewas: amountPesewas, reason },
        { "Idempotency-Key": newIdempotencyKey() }),
    async listAudit() {
      throw new ApiError(501,
        "Audit log is write-only in the backend; contact-reveals below are the readable audit surface.",
        "AUDIT_LOG_NOT_AVAILABLE");
    },
  };
}