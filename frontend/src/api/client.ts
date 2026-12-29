import type {
  AdminBoard, AuditEntry, CourierQuoteCreate, CourierQuoteResponse,
  TokenResponse, YenkoPaApi,
} from "./types";
import { quoteBreakdown } from "../lib/pricing";
import { AUTH_CHANGED_EVENT } from "../lib/auth";
import { inferUploadMimeType } from "../lib/upload";

const TOKEN_KEY = "yenkopa.access_token";
const REFRESH_KEY = "yenkopa.refresh_token";
export const getAccessToken = () => localStorage.getItem(TOKEN_KEY);
export const getRefreshToken = () => localStorage.getItem(REFRESH_KEY);
/** A stored refresh token alone is still a live session: the access
 *  token (15 min) is renewed from it on the next 401 (see call()). */
export const hasSession = () => Boolean(getAccessToken() || getRefreshToken());
function notifyAuthChanged() {
  // Layout header listens for this so Sign in <-> account updates without reload.
  if (typeof window !== "undefined")
    window.dispatchEvent(new Event(AUTH_CHANGED_EVENT));
}
/** Store the full token pair. The refresh token must be kept: dropping
 *  it (the old behaviour) signed users out when the access token
 *  expired after ~15 minutes. */
export const setTokens = (tokens: TokenResponse | null) => {
  if (tokens) {
    localStorage.setItem(TOKEN_KEY, tokens.access_token);
    localStorage.setItem(REFRESH_KEY, tokens.refresh_token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
  }
  notifyAuthChanged();
};
export const clearSession = () => setTokens(null);
export const setAccessToken = (t: string | null) => {
  // Clearing the access token ends the session, refresh token included.
  if (!t) { clearSession(); return; }
  localStorage.setItem(TOKEN_KEY, t);
  notifyAuthChanged();
};

export class ApiError extends Error {
  /** Stable backend machine code, e.g. CODE_LOCKED, OFFER_EXPIRED. */
  constructor(public status: number, message: string,
    public code: string | null = null,
    public providerCode: string | null = null,
    public providerMessage: string | null = null,
    public providerStatus: number | null = null) { super(message); }
}

export const newIdempotencyKey = (): string =>
  globalThis.crypto?.randomUUID?.()
  ?? `ykp-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;

/** Live client: talks to VITE_API_BASE_URL (must include /api/v1). */
export function createLiveApi(baseUrl: string): YenkoPaApi {
  const base = baseUrl.replace(/\/$/, "");
  // Paths whose 401 means "bad credentials/code", not an expired
  // session: never refresh-retry them, never clear a stored session.
  const NO_REFRESH_PATHS = ["/auth/login", "/auth/refresh", "/auth/register",
    "/auth/verify-phone", "/auth/resend-verification",
    "/auth/password-reset/request", "/auth/password-reset/confirm"];
  // Single-flight: concurrent 401s share one refresh. Refresh tokens
  // rotate server-side, so parallel refreshes would invalidate each
  // other and sign the user out.
  let refreshInFlight: Promise<boolean> | null = null;
  function refreshSession(): Promise<boolean> {
    if (!refreshInFlight) {
      refreshInFlight = (async () => {
        const refreshToken = getRefreshToken();
        if (!refreshToken) return false;
        let res: Response;
        try {
          res = await fetch(`${base}/auth/refresh`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: refreshToken }),
          });
        } catch {
          return false; // network/cold start: keep tokens, retry later
        }
        if (res.status === 401) {
          // Refresh token rejected/expired/revoked: session is over.
          // Only clear if nobody stored a newer session meanwhile.
          if (getRefreshToken() === refreshToken) clearSession();
          return false;
        }
        if (!res.ok) return false; // transient server error: keep tokens
        const tokens = (await res.json()) as TokenResponse;
        if (getRefreshToken() === refreshToken) setTokens(tokens);
        return true;
      })().finally(() => { refreshInFlight = null; });
    }
    return refreshInFlight;
  }

  async function call<T>(path: string, init: RequestInit = {},
    retried = false): Promise<T> {
    const headers: Record<string, string> =
      init.body instanceof FormData ? {} : { "Content-Type": "application/json" };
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
      // Expired access token: renew once from the refresh token and
      // replay the original request (same body/headers, new bearer).
      if (res.status === 401 && !retried
          && !NO_REFRESH_PATHS.some((p) => path.startsWith(p))) {
        const current = getAccessToken();
        if (current && current !== token) {
          // Another call/tab already rotated the session: just retry.
          return call<T>(path, init, true);
        }
        if (getRefreshToken() && await refreshSession())
          return call<T>(path, init, true);
        if (!getRefreshToken()) clearSession();
      }
      let detail = `Request failed (${res.status}).`;
      let code: string | null = null;
      let providerCode: string | null = null;
      let providerMessage: string | null = null;
      let providerStatus: number | null = null;
      try {
        const body = await res.json();
        detail = typeof body?.detail === "string" ? body.detail
          : body?.detail?.detail ?? detail;
        code = typeof body?.detail?.code === "string" ? body.detail.code : null;
        providerCode = typeof body?.detail?.provider_code === "string"
          ? body.detail.provider_code : null;
        providerMessage = typeof body?.detail?.provider_message === "string"
          ? body.detail.provider_message : null;
        providerStatus = typeof body?.detail?.provider_status === "number"
          ? body.detail.provider_status : null;
        // Storage diagnostics must reach the screen, not just the
        // network tab: append provider code/message to the message
        // every page renders via errMsg().
        if (providerCode) {
          detail += ` (provider_code: ${providerCode}`
            + (providerMessage ? ` — ${providerMessage}` : "")
            + (providerStatus ? `, HTTP ${providerStatus}` : "") + ")";
        }
      } catch { /* keep default */ }
      throw new ApiError(res.status, detail, code, providerCode, providerMessage, providerStatus);
    }
    return (await res.json()) as T;
  }
  const post = <T>(path: string, body: unknown, headers?: Record<string, string>) =>
    call<T>(path, { method: "POST", body: JSON.stringify(body), headers });
  // Server-side upload proxy: browser -> API -> private storage.
  // No presigned PUT, so no storage CORS/signature failure mode.
  async function uploadViaProxy(file: File, purpose: string): Promise<string> {
    const mime = inferUploadMimeType(file);
    const named = file.type === mime ? file
      : new File([file], file.name, { type: mime });
    const form = new FormData();
    form.append("purpose", purpose);
    form.append("file", named);
    const res = await call<{ storage_key: string }>("/uploads",
      { method: "POST", body: form });
    return res.storage_key;
  }

  return {
    mode: "live",
    register: (phone, password, fullName) => post("/auth/register", { phone, password, full_name: fullName }),
    updateProfileName: (fullName: string) => call("/customers/me", { method: "PATCH", body: JSON.stringify({ first_name: fullName.trim().split(/\s+/)[0], last_name: fullName.trim().split(/\s+/).slice(1).join(" ") || null }) }),
    verifyPhone: (phone, code) => post("/auth/verify-phone", { phone, code }),
    async login(phone, password) {
      const tokens = await post<TokenResponse>("/auth/login", { phone, password });
      setTokens(tokens);
      return tokens;
    },
    async logout() {
      // Revoke this device's native push token first (key shared
      // with lib/native.ts DEVICE_TOKEN_STORAGE_KEY), so offers stop
      // reaching a signed-out phone. Best effort: logout proceeds
      // even if the API is unreachable.
      try {
        const deviceToken = localStorage.getItem("yenkopa.device_token");
        if (deviceToken) {
          await call("/push/device-tokens", { method: "DELETE",
            body: JSON.stringify({ token: deviceToken }) })
            .catch(() => undefined);
          localStorage.removeItem("yenkopa.device_token");
          localStorage.removeItem("yenkopa.native_opt_in");
        }
      } catch { /* storage unavailable */ }
      // Revoke the server session (refresh token dies with it); local
      // tokens are cleared even if the request cannot reach the API.
      try { await post("/auth/logout", {}); }
      finally { clearSession(); }
    },
    requestPasswordReset: (phone) =>
      post("/auth/password-reset/request", { phone }),
    confirmPasswordReset: (phone, code, newPassword) =>
      post("/auth/password-reset/confirm",
        { phone, code, new_password: newPassword }),
    me: () => call("/auth/me"),
    listSavedAddresses: () => call("/customers/me/addresses"),
    createSavedAddress: (payload) => post("/customers/me/addresses", payload),
    updateSavedAddress: (addressId, payload) =>
      call(`/customers/me/addresses/${encodeURIComponent(addressId)}`,
        { method: "PATCH", body: JSON.stringify(payload) }),
    deleteSavedAddress: (addressId) =>
      call(`/customers/me/addresses/${encodeURIComponent(addressId)}`,
        { method: "DELETE" }),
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
    getPushConfig: () => call("/push/config"),
    savePushSubscription: (payload) =>
      call("/push/subscriptions", { method: "PUT", body: JSON.stringify(payload) }),
    deletePushSubscription: (endpoint) =>
      call("/push/subscriptions", { method: "DELETE", body: JSON.stringify({ endpoint }) }),
    saveDeviceToken: (token, platform) =>
      call("/push/device-tokens", { method: "PUT",
        body: JSON.stringify({ token, platform }) }),
    deleteDeviceToken: (token) =>
      call("/push/device-tokens", { method: "DELETE",
        body: JSON.stringify({ token }) }),
    getMerchant: () => call("/merchants/me"),
    applyAsMerchant: (payload) => post("/merchants", payload),
    updateMerchant: (payload) => call("/merchants/me", { method: "PATCH", body: JSON.stringify(payload) }),
    listBranches: () => call("/merchants/me/branches"),
    addBranch: (payload) => post("/merchants/me/branches", payload),
    getMerchantSettlements: () => call("/merchants/me/settlements"),
    getMerchantInvoices: () => call("/merchants/me/invoices"),
    createBulkQuotes: (items) => post("/merchants/me/bulk-quotes", { items }),
    reissueCodes: (orderId) =>
      post(`/courier/orders/${encodeURIComponent(orderId)}/reissue-codes`, {}),
    cancelOrder: (orderId, reason) =>
      post(`/courier/orders/${encodeURIComponent(orderId)}/cancel`,
        { reason: reason ?? null }, { "Idempotency-Key": newIdempotencyKey() }),
    listMyClaims: (orderId) =>
      call(`/courier/orders/${encodeURIComponent(orderId)}/claims`),
    fileClaim: (orderId, payload) =>
      post(`/courier/orders/${encodeURIComponent(orderId)}/claims`, payload,
        { "Idempotency-Key": newIdempotencyKey() }),
    async uploadClaimEvidence(file) {
      return uploadViaProxy(file, "CLAIM_EVIDENCE");
    },
    getRating: (taskId) =>
      call(`/deliveries/${encodeURIComponent(taskId)}/rating`),
    rateDelivery: (taskId, stars, comment) =>
      post(`/deliveries/${encodeURIComponent(taskId)}/rating`,
        { stars, comment: comment ?? null }),
    getTracking: (token) => call(`/track/${encodeURIComponent(token)}`),
    getSenderTracking: (orderId) =>
      call(`/courier/orders/${encodeURIComponent(orderId)}/tracking`),
    revealRiderContact: (orderId) =>
      post(`/courier/orders/${encodeURIComponent(orderId)}/rider-contact`, {}),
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
    getCurrentJob: () => call("/riders/me/current-job"),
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
      const rows = await call<any[]>("/riders/me/earnings/history");
      return rows.map((r) => ({
        taskId: r.task_id, reference: r.reference,
        completedAt: r.completed_at, earningsPesewas: r.earnings_pesewas,
        codCollectedPesewas: r.cod_collected_pesewas,
      }));
    },
    async uploadProofPhoto(file) {
      return uploadViaProxy(file, "PROOF_PHOTO");
    },
    async uploadRiderDocument(file) {
      return uploadViaProxy(file, "RIDER_DOCUMENT");
    },

    /* F4 admin — board/tasks/dispatch/pricing/audit reads are live
       (deliveries.ops / deliveries.audit, views audited). */
    async getBoard(): Promise<AdminBoard> {
      const raw = await call<any>("/admin/ops/board");
      return {
        generatedAt: raw.generated_at,
        riders: raw.riders.map((r: any) => ({
          riderId: r.rider_id, name: r.name, status: r.status,
          isOnline: r.is_online, latitude: r.latitude,
          longitude: r.longitude, lastLocationAt: r.last_location_at,
          activeTaskReference: r.active_task_reference,
          codOutstandingPesewas: r.cod_outstanding_pesewas,
          codCapPesewas: r.cod_cap_pesewas,
          documents: r.documents.map((d: any) => ({
            type: d.type, status: d.status, expiresOn: d.expires_on })),
        })),
        tasks: raw.tasks.map((task: any) => ({
          taskId: task.task_id, orderId: task.order_id ?? "",
          reference: task.reference ?? task.task_id, status: task.status,
          riderId: task.assigned_rider_id, riderName: task.rider_name,
          pickupArea: task.pickup_area ?? "", dropoffArea: task.dropoff_area ?? "",
          pickup: task.pickup ?? { latitude: 0, longitude: 0 },
          dropoff: task.dropoff ?? { latitude: 0, longitude: 0 },
          paymentMethod: task.payment_method ?? "",
          codAmountPesewas: task.cod_amount_pesewas,
          deliveryFeePesewas: task.delivery_fee_pesewas,
          declaredValuePesewas: task.declared_value_pesewas,
          protectionSelected: task.protection_selected,
          createdAt: task.created_at, updatedAt: task.updated_at,
          timeline: task.timeline.map((e: any) => ({
            status: e.status, at: e.at, note: e.note ?? undefined })),
        })),
        offers: raw.offers.map((o: any) => ({
          offerId: o.offer_id, taskId: o.task_id,
          reference: o.reference ?? o.task_id,
          riderName: o.rider_name ?? o.rider_id, status: o.status,
          ringM: o.ring_m, offeredAt: o.offered_at,
          expiresAt: o.expires_at,
          distanceToPickupM: o.distance_to_pickup_m,
        })),
      };
    },
    async getDispatchMonitor() {
      const raw = await call<any>("/admin/ops/dispatch-monitor");
      return {
        onlineRiders: raw.online_riders, searchingTasks: raw.searching_tasks,
        liveOffers: raw.live_offers,
        diagnostics: (raw.diagnostics ?? []).map((d: any) => ({
          taskId: d.task_id, reference: d.reference,
          pickupArea: d.pickup_area ?? null,
          searchingStartedAt: d.searching_started_at,
          riders: d.riders.map((r: any) => ({
            riderId: r.rider_id, riderName: r.rider_name,
            eligible: r.eligible, isReoffer: r.is_reoffer,
            reasons: r.reasons, isOnline: r.is_online,
            locationAgeSeconds: r.location_age_seconds,
            locationAccuracyM: r.location_accuracy_m ?? null,
            distanceToPickupM: r.distance_to_pickup_m })),
        })),
      };
    },
    getPricingConfig: () => call("/admin/ops/pricing-config"),
    listAdminRiders: (status) =>
      call(`/admin/riders${status ? `?status=${encodeURIComponent(status)}` : ""}`),
    reviewRider: (id, action, reason) =>
      post(`/admin/riders/${id}/${action}`, { reason }),
    listAdminMerchants: (status) =>
      call(`/admin/merchants${status ? `?status=${encodeURIComponent(status)}` : ""}`),
    reviewMerchant: (id, action, reason) =>
      post(`/admin/merchants/${id}/${action}`, { reason }),
    listAdminCustomers: (q, limit) => {
      const params = new URLSearchParams();
      if (q?.trim()) params.set("q", q.trim());
      if (limit) params.set("limit", String(limit));
      const suffix = params.toString();
      return call(`/admin/customers${suffix ? `?${suffix}` : ""}`);
    },
    getAdminReport: () => call("/admin/reports/summary"),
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
    getPaymentConfig: () => call("/payments/config"),
    createPrepaidIntent: (orderId) =>
      post(`/courier/orders/${orderId}/payment-intents`,
        { purpose: "PREPAID_DELIVERY_FEE" },
        { "Idempotency-Key": newIdempotencyKey() }),
    codMomoCheckout: (taskId) =>
      post(`/deliveries/${taskId}/cod-momo-checkout`, {}),
    listPaymentIntents: () => call("/admin/money/payment-intents"),
    listWebhookEvents: () => call("/admin/money/webhook-events"),
    reconcilePayments: () => post("/admin/money/reconcile", {}),
    reverifyPayment: (intentId) =>
      post(`/admin/money/payment-intents/${intentId}/reverify`, {}),
    markPaymentPaid: (intentId, evidence) =>
      post(`/admin/money/payment-intents/${intentId}/mark-paid`,
        { evidence_reference: evidence }),
    async listAudit(): Promise<AuditEntry[]> {
      const raw = await call<any>("/admin/ops/audit-log?limit=100");
      return raw.entries.map((e: any) => ({
        id: e.id, at: e.created_at,
        actor: e.actor_user_id ?? "system", action: e.action,
        target: e.entity_id ?? e.entity_type,
        detail: e.reason ?? e.entity_type,
      }));
    },
  };
}