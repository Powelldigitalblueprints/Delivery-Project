/**
 * Typed contracts mirroring the FastAPI backend on main (verified 2026-12-24,
 * main 6a05127). Base prefix: /api/v1. All money is integer pesewas.
 *
 * Auth reality check: backend is register (phone + password >= 12 chars)
 * -> 6-digit SMS OTP verify-phone -> login (phone + password) -> JWT pair.
 * There is NO passwordless OTP-login endpoint yet; the UI follows the real
 * contract and labels the gap instead of inventing an endpoint.
 */
import type { DeliveryFeePayer, PaymentMethod } from "../lib/pricing";
import type { BranchCreate, MerchantApplication, MerchantBranch, MerchantProfile, MerchantUpdate } from "../lib/merchant";
export type { BranchCreate, MerchantApplication, MerchantBranch, MerchantProfile, MerchantUpdate };
export type { DeliveryFeePayer, PaymentMethod };

export interface TokenResponse {
  access_token: string; refresh_token: string; token_type: string;
  access_expires_at: string; refresh_expires_at: string;
}
export interface UserResponse { id: string; phone_e164: string; email: string | null; status: string; display_name?: string | null;
  roles: string[]; permissions: string[] }
export interface MessageResponse { message: string }

/** Backend saved address (GET/POST/PATCH/DELETE /customers/me/addresses).
 *  recipient_name/phone are required by the backend schema; latitude and
 *  longitude are nullable there, so a row without a pin cannot be reused
 *  as a booking place (lib/places drops it from the synced list). */
export interface CustomerAddress {
  id: string; user_id: string; label: string;
  recipient_name: string; recipient_phone_e164: string;
  address_line_1: string; address_line_2: string | null;
  area: string; city: string; region: string; country_code: string;
  postal_code: string | null;
  latitude: number | null; longitude: number | null;
  place_id: string | null; delivery_instructions: string | null;
  is_default: boolean; created_at: string; updated_at: string;
}
export interface CustomerAddressCreate {
  label: string; recipient_name: string; recipient_phone: string;
  address_line_1: string; address_line_2?: string | null;
  area: string; city: string; region: string; country_code?: string;
  postal_code?: string | null;
  latitude: number; longitude: number;
  place_id?: string | null; delivery_instructions?: string | null;
  is_default?: boolean;
}

export interface AddressSnapshot {
  address_text: string; area: string; city: string;
  landmark: string | null; ghana_post_gps: string | null;
  latitude: number; longitude: number;
}
export interface PackageDetails {
  category: "PARCEL" | "FOOD" | "ELECTRONICS" | "CLOTHING" | "FRAGILE_GOODS" | "OTHER";
  description: string; weight_kg: number; size_band: "SMALL" | "MEDIUM" | "LARGE";
  declared_value_pesewas: number; fragile: boolean;
  prohibited_items_attested: boolean; attestation_version: string;
}
export interface CourierQuoteCreate {
  sender_name: string; sender_phone: string;
  recipient_name: string; recipient_phone: string;
  pickup: AddressSnapshot; dropoff: AddressSnapshot; package: PackageDetails;
  payment_method: PaymentMethod; delivery_fee_payer: DeliveryFeePayer | null;
  cod_amount_pesewas: number; declared_value_protection: boolean;
  leave_at_door: boolean; leave_at_door_instruction: string | null;
}
export interface CourierQuoteResponse {
  id: string; status: string; distance_m: number; straight_line_m: number;
  distance_source: string; delivery_fee_pesewas: number;
  /** Routed duration only; null on the straight-line fallback. */
  eta_minutes?: number | null; eta_source?: string | null;
  rider_earnings_estimate_pesewas: number; cod_amount_pesewas: number;
  cod_fee_pesewas: number; protection_selected: boolean;
  protection_fee_pesewas: number; total_collectable_pesewas: number;
  currency: string; payment_method: string; delivery_fee_payer: string;
  pricing_snapshot: Record<string, unknown>; quoted_at: string; expires_at: string;
  /** Mock-only local estimate range (labelled straight-line in UI). */
  eta_min_minutes?: number; eta_max_minutes?: number;
  /** Frontend-only: sender-borne 3.5% COD-MoMo fee (F-D4), not in totals. */
  cod_momo_sender_fee_pesewas?: number;
}
export interface CourierOrderResponse {
  id: string; reference: string; quote_id: string; delivery_task_id: string;
  status: string; payment_method: string; payment_state: string;
  delivery_fee_pesewas: number; cod_amount_pesewas: number; cod_fee_pesewas: number;
  protection_selected: boolean; protection_fee_pesewas: number;
  total_collectable_pesewas: number; currency: string; leave_at_door: boolean;
  pin_sms_enqueued: boolean;
  /** Plain codes returned exactly once, in the confirm response. Never store. */
  pickup_code: string | null; delivery_pin: string | null;
  tracking_token: string | null; tracking_url: string | null;
  confirmed_at: string; created_at: string;
  codes_reissue_count?: number;
}
export interface CodeReissueResponse {
  order_id: string; reference: string;
  /** New plain codes, shown once. Never store. */
  pickup_code: string; delivery_pin: string;
  codes_reissue_count: number; reissues_remaining: number;
  pin_sms_enqueued: boolean;
}
/** Coordinates the tracking map can draw when present. CONTRACT GAP (F2):
 *  the backend tracking responses do not send pickup/dropoff coordinates
 *  yet (exposure discipline — recipient view is area/city only), nor a
 *  task_id the recipient could open the WebSocket with. These optional
 *  Backend now sends task_id + pickup/dropoff points (F2 gap closed). */
export interface TrackingPoint { latitude: number; longitude: number }

/** Rider card data, only while actively assigned. photo_url is the
 *  rider's APPROVED profile photo as a short-lived presigned URL from
 *  private storage; null = no approved photo (initial-avatar
 *  fallback). The rider's phone is NEVER in this payload — see
 *  RiderContactResponse (D7 logged reveal, sender only). */
export interface TrackingRider {
  first_name: string; vehicle_type: string | null;
  vehicle_colour: string | null; vehicle_registration: string | null;
  rating_average?: number | null; rating_count?: number;
  photo_url?: string | null; photo_url_expires_at?: string | null;
}

/** POST /courier/orders/{order_id}/rider-contact — sender only,
 *  after assignment, every reveal logged server-side (D7). */
export interface RiderContactResponse {
  order_id: string; task_id: string; rider_first_name: string;
  phone_e164: string; revealed_at: string;
}

export interface RecipientTrackingResponse {
  reference: string; status: string; is_terminal: boolean;
  dropoff_area: string; dropoff_city: string;
  rider: TrackingRider | null;
  position: { latitude: number; longitude: number; accuracy_m: number | null;
    recorded_at: string; age_seconds: number; is_stale: boolean } | null;
  eta_minutes: number | null; eta_target: string | null;
  eta_source?: string | null; eta_distance_m?: number | null;
  timeline: Array<{ status: string; at: string }>;
  delivered_at: string | null; updated_at: string;
  /** Optional/future (see TrackingPoint note): not sent by backend yet. */
  task_id?: string | null;
  pickup?: TrackingPoint | null;
  dropoff?: TrackingPoint | null;
}

/** GET /courier/orders/{order_id}/tracking (sender, bearer auth). */
export interface SenderTrackingResponse extends RecipientTrackingResponse {
  order_id: string; task_id: string;
  pickup_area: string; pickup_city: string;
  proof_type: string | null; share_link_expires_at: string | null;
}
export interface OfferResponse {
  id: string; task_id: string; status: string; ring_m: number;
  distance_to_pickup_m: number | null; pickup_area: string | null;
  dropoff_area: string | null; trip_distance_m: number | null;
  delivery_fee_pesewas: number | null; rider_earnings_estimate_pesewas: number | null;
  cod_amount_pesewas: number | null; currency: string;
  offered_at: string; expires_at: string;
}
export interface AvailabilityResponse {
  rider_id: string; is_online: boolean; online_since: string | null;
  last_latitude: number | null; last_longitude: number | null;
  last_location_at: string | null;
}

/* ---- F3 rider contracts (backend slices 1/4/5/7, verified 2026-12-24) ---- */

/** GET/POST /riders/me[/apply] — status PENDING/APPROVED/REJECTED/SUSPENDED. */
export interface RiderProfileResponse {
  id: string; user_id: string; first_name: string; last_name: string;
  date_of_birth: string; emergency_contact_name: string;
  emergency_contact_phone_e164: string; status: string;
  rejection_reason: string | null; reviewed_at: string | null;
  created_at: string; updated_at: string;
  /** Sender ratings aggregate; average null until first rating. */
  rating_average?: number | null; rating_count?: number;
}
/** POST/GET /deliveries/{task_id}/rating — sender, DELIVERED only,
 *  one rating per delivery; re-rating updates the same row. */
export interface RatingResponse {
  id: string; task_id: string; order_id: string;
  rider_id: string | null; stars: number; comment: string | null;
  created_at: string;
  rider_rating_average: number | null; rider_rating_count: number;
}
export interface RiderApplicationCreate {
  first_name: string; last_name: string; date_of_birth: string;
  emergency_contact_name: string; emergency_contact_phone: string;
}
export type VehicleType = "MOTORCYCLE" | "CAR" | "VAN" | "BICYCLE";
export interface RiderVehicleCreate {
  vehicle_type: VehicleType; make: string; model: string;
  colour: string; registration_number: string;
}
export interface RiderVehicleResponse extends RiderVehicleCreate {
  id: string; rider_id: string; is_active: boolean;
  created_at: string; updated_at: string;
}
export type RiderDocumentType = "GOVERNMENT_ID" | "DRIVERS_LICENCE"
  | "VEHICLE_REGISTRATION" | "VEHICLE_INSURANCE" | "PROFILE_PHOTO";
/** storage_key comes from uploadRiderDocument (presign + PUT to
 *  private storage); mock assigns a SAMPLE key. */
export interface RiderDocumentCreate {
  document_type: RiderDocumentType; storage_key: string;
  original_filename: string; mime_type: string; expires_on: string | null;
}
export interface RiderDocumentResponse {
  id: string; rider_id: string; document_type: string;
  original_filename: string; mime_type: string; expires_on: string | null;
  status: string; review_note: string | null; reviewed_at: string | null;
  created_at: string;
}

/** Full party detail — only from GET /deliveries/{task_id}/job, only for
 *  the assigned rider, every reveal logged (D7). Offers never carry it. */
export interface JobParty {
  name: string; phone_e164: string; address_text: string; area: string;
  city: string; landmark: string | null; ghana_post_gps: string | null;
  latitude: number; longitude: number;
}
export interface JobResponse {
  task_id: string; order_id: string; reference: string; status: string;
  proof_type: string | null; payment_method: string; payment_state: string;
  delivery_fee_pesewas: number; cod_amount_pesewas: number;
  cod_fee_pesewas: number; total_collectable_pesewas: number;
  currency: string; package_category: string; package_description: string;
  package_weight_kg: number; package_size_band: string;
  package_fragile: boolean; leave_at_door: boolean;
  leave_at_door_instruction: string | null;
  sender: JobParty; recipient: JobParty;
  cancel_fee_pesewas: number; cancel_fee_state: string;
  assigned_at: string | null; picked_up_at: string | null;
  delivered_at: string | null;
  pickup_code_attempts: number; delivery_pin_attempts: number;
  pickup_code_locked_at: string | null; delivery_pin_locked_at: string | null;
  code_max_attempts: number;
  arriving_pickup_at: string | null; arriving_dropoff_at: string | null;
  unable_at: string | null; returning_at: string | null;
  returned_at: string | null;
  cod_collection_status: string | null;
  cod_collected_pesewas: number | null;
  cod_outstanding_pesewas: number | null;
}
export interface CompleteDeliveryPayload {
  pin: string | null;
  without_pin_reason: string | null;
  proof_photo_key: string | null;
  cod_collected_pesewas: number | null;
  cod_collection_method: "CASH" | "MOMO" | null;
  cod_reference: string | null;
}
export interface CodCollectionResponse {
  id: string; order_id: string; task_id: string; rider_id: string;
  method: string; status: string; expected_goods_pesewas: number;
  expected_fee_pesewas: number; expected_cod_fee_pesewas: number;
  expected_total_pesewas: number; collected_total_pesewas: number;
  collected_goods_pesewas: number; remitted_pesewas: number;
  outstanding_pesewas: number; reference: string | null;
  collected_at: string; remit_due_at: string | null;
}
/** GET /riders/me/earnings — totals only; no today/week/per-job rows yet. */
export interface RiderEarningsResponse {
  rider_id: string; earnings_owed_pesewas: number;
  fee_cash_held_pesewas: number; cod_cash_outstanding_pesewas: number;
  cod_cash_cap_pesewas: number; cod_max_per_order_pesewas: number;
  cod_on_probation: boolean; cod_overdue_pesewas: number;
  completed_deliveries: number;
}
export interface RemittanceResponse {
  id: string; rider_id: string; amount_pesewas: number; method: string;
  reference: string | null; outstanding_after_pesewas: number;
  created_at: string;
}
/** Per-job earnings history (GET /riders/me/earnings/history). */
export interface EarningsHistoryEntry {
  taskId: string; reference: string; completedAt: string;
  earningsPesewas: number; codCollectedPesewas: number;
}


/* ---- Merchant settlements / derived invoices / bulk quotes ---- */
export interface MerchantSettlementRow {
  order_id: string; reference: string; method: string; status: string;
  expected_goods_pesewas: number; expected_total_pesewas: number;
  collected_goods_pesewas: number; collected_total_pesewas: number;
  remitted_pesewas: number; outstanding_pesewas: number;
  collected_at: string; remit_due_at: string | null;
}
export interface MerchantSettlementsResponse {
  currency: string; items: MerchantSettlementRow[];
  totals: { count: number; expected_goods_pesewas: number;
    expected_total_pesewas: number; collected_goods_pesewas: number;
    collected_total_pesewas: number; remitted_pesewas: number;
    outstanding_pesewas: number };
}
export interface MerchantInvoiceRow {
  order_id: string; reference: string; status: string;
  payment_method: string; payment_state: string;
  delivery_fee_pesewas: number; protection_fee_pesewas: number;
  cod_fee_pesewas: number; total_fees_pesewas: number; created_at: string;
}
export interface MerchantInvoicesResponse {
  currency: string;
  /** Rows are derived from order records, not issued tax invoices. */
  derived: boolean; items: MerchantInvoiceRow[];
  totals: { count: number; delivery_fee_pesewas: number;
    protection_fee_pesewas: number; cod_fee_pesewas: number;
    total_fees_pesewas: number };
}
export interface MerchantBulkQuoteItemResult {
  index: number; ok: boolean; quote: CourierQuoteResponse | null;
  error_code: string | null; error_detail: string | null;
}
export interface MerchantBulkQuoteResponse {
  items: MerchantBulkQuoteItemResult[]; quoted_count: number; failed_count: number;
}

/** The surface every page uses. Mock and live implementations both satisfy it. */
export interface PushConfigResponse {
  enabled: boolean;
  public_key: string | null;
  /* Native (FCM) channel configured on the backend. */
  fcm_enabled?: boolean;
}
export interface PushSubscriptionPayload {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

export interface YenkoPaApi extends AdminApi {
  readonly mode: "mock" | "live";
  register(phone: string, password: string, fullName?: string): Promise<MessageResponse>;
  verifyPhone(phone: string, code: string): Promise<MessageResponse>;
  login(phone: string, password: string): Promise<TokenResponse>;
  /** Revoke the server session and clear stored tokens. */
  logout(): Promise<void>;
  /** SMS-code password reset (backend /auth/password-reset/*). */
  requestPasswordReset(phone: string): Promise<MessageResponse>;
  confirmPasswordReset(phone: string, code: string,
    newPassword: string): Promise<MessageResponse>;
  me(): Promise<UserResponse>;
  /** Saved places synced to the account (/customers/me/addresses). */
  listSavedAddresses(): Promise<CustomerAddress[]>;
  createSavedAddress(payload: CustomerAddressCreate): Promise<CustomerAddress>;
  updateSavedAddress(addressId: string,
    payload: Partial<CustomerAddressCreate>): Promise<CustomerAddress>;
  deleteSavedAddress(addressId: string): Promise<CustomerAddress>;
  updateProfileName(fullName: string): Promise<unknown>;
  createQuote(payload: CourierQuoteCreate): Promise<CourierQuoteResponse>;
  confirmOrder(quoteId: string, idempotencyKey: string): Promise<CourierOrderResponse>;
  listOrders(): Promise<CourierOrderResponse[]>;
  reissueCodes(orderId: string): Promise<CodeReissueResponse>;
  cancelOrder(orderId: string, reason?: string): Promise<{ order_id: string; reference: string; status: string; cancel_fee_pesewas: number; cancel_fee_state: string }>;
  listMyClaims(orderId: string): Promise<ClaimResponse[]>;
  fileClaim(orderId: string, payload: { claim_type: "DAMAGE" | "LOSS"; description: string; claimed_amount_pesewas: number; evidence_photo_keys: string[] }): Promise<ClaimResponse>;
  uploadClaimEvidence(file: File): Promise<string>;
  /** Sender's own rating for a delivery, or null if not rated yet. */
  getRating(taskId: string): Promise<RatingResponse | null>;
  /** Rate/update the rider 1-5 stars after DELIVERED. */
  rateDelivery(taskId: string, stars: number,
    comment?: string | null): Promise<RatingResponse>;
  getTracking(token: string): Promise<RecipientTrackingResponse>;
  getSenderTracking(orderId: string): Promise<SenderTrackingResponse>;
  /** Reveal the assigned rider's phone for the call action (D7:
   *  sender only, after assignment, logged). 409 before assignment
   *  and after the delivery ends. */
  revealRiderContact(orderId: string): Promise<RiderContactResponse>;
  setAvailability(isOnline: boolean): Promise<AvailabilityResponse>;
  listOffers(): Promise<OfferResponse[]>;
  respondToOffer(offerId: string, accept: boolean): Promise<OfferResponse>;
  /* F3 rider */
  getRiderProfile(): Promise<RiderProfileResponse>;
  applyAsRider(payload: RiderApplicationCreate): Promise<RiderProfileResponse>;
  listVehicles(): Promise<RiderVehicleResponse[]>;
  addVehicle(payload: RiderVehicleCreate): Promise<RiderVehicleResponse>;
  listDocuments(): Promise<RiderDocumentResponse[]>;
  submitDocument(payload: RiderDocumentCreate): Promise<RiderDocumentResponse>;
  /** POST /riders/me/location — heartbeat while online/on a job. */
  postLocation(latitude: number, longitude: number,
    accuracyM: number | null): Promise<AvailabilityResponse>;
  /** GET /deliveries/{task_id}/job — assigned rider only, reveal logged.
   *  GAP: no "current job" endpoint; the app persists task_id on accept.
   *  Terminal jobs 404 here (phones hide again), so keep the last
   *  transition response for the delivered/returned summary. */
  getJob(taskId: string): Promise<JobResponse>;
  /** GET /riders/me/current-job — recover active job after restart. */
  getCurrentJob(): Promise<JobResponse>;
  arrivePickup(taskId: string): Promise<JobResponse>;
  confirmPickup(taskId: string, code: string): Promise<JobResponse>;
  depart(taskId: string): Promise<JobResponse>;
  arriveDropoff(taskId: string): Promise<JobResponse>;
  completeDelivery(taskId: string,
    payload: CompleteDeliveryPayload): Promise<JobResponse>;
  unableToDeliver(taskId: string, reason: string,
    contactAttempts: number): Promise<JobResponse>;
  returnComplete(taskId: string, code: string): Promise<JobResponse>;
  getEarnings(): Promise<RiderEarningsResponse>;
  recordRemittance(amountPesewas: number, method: "MOMO" | "CASH",
    reference: string | null): Promise<RemittanceResponse>;
  getEarningsHistory(): Promise<EarningsHistoryEntry[]>;
  /** POST /uploads multipart proxy (PROOF_PHOTO) to private storage;
   *  returns storage_key. Fails closed if storage unconfigured. */
  uploadProofPhoto(file: File): Promise<string>;
  /** POST /uploads multipart proxy (RIDER_DOCUMENT); returns storage_key
   *  to submit with submitDocument. Mock returns a SAMPLE key. */
  uploadRiderDocument(file: File): Promise<string>;
  /* F5 Bachs */
  getPaymentConfig(): Promise<PaymentConfigResponse>;
  createPrepaidIntent(orderId: string): Promise<PaymentIntentResponse>;
  codMomoCheckout(taskId: string): Promise<CodMomoCheckoutResponse>;
  /* Merchant workspace: profile/branches, settlements, derived invoices, bulk quotes. */
  /* Web Push opt-in (VAPID). Config is fail-closed: enabled=false
   * until the backend VAPID env is set. */
  getPushConfig(): Promise<PushConfigResponse>;
  savePushSubscription(payload: PushSubscriptionPayload):
    Promise<{ id: string; subscribed: boolean }>;
  deletePushSubscription(endpoint: string):
    Promise<{ subscribed: boolean; removed: boolean }>;
  /* Native app (FCM) device token. Register is fail-closed 503
     until the backend FCM env is set; delete always works. */
  saveDeviceToken(token: string, platform: "android" | "ios"):
    Promise<{ id: string; registered: boolean }>;
  deleteDeviceToken(token: string):
    Promise<{ registered: boolean; removed: boolean }>;
  getMerchant(): Promise<MerchantProfile>;
  applyAsMerchant(payload: MerchantApplication): Promise<MerchantProfile>;
  updateMerchant(payload: MerchantUpdate): Promise<MerchantProfile>;
  listBranches(): Promise<MerchantBranch[]>;
  addBranch(payload: BranchCreate): Promise<MerchantBranch>;
  getMerchantSettlements(): Promise<MerchantSettlementsResponse>;
  getMerchantInvoices(): Promise<MerchantInvoicesResponse>;
  createBulkQuotes(items: CourierQuoteCreate[]): Promise<MerchantBulkQuoteResponse>;
}

/* ---- F4 admin contracts (slice 8 + money/claims, verified 2026-12-24) ---- */
import type { AdminBoard, DispatchMonitor } from "../lib/admin";
export type { AdminBoard, BoardRider, BoardTask, DispatchMonitor,
  DispatchOfferView, RiderEligibility, TaskDiagnostics } from "../lib/admin";

export interface AdminRiderResponse extends RiderProfileResponse {
  reviewed_by: string | null;
  suspension_effects: Record<string, unknown> | null;
}
/** GET /admin/merchants (merchants.review) — merchant profile + reviewer. */
export interface AdminMerchantResponse extends MerchantProfile {
  reviewed_by: string | null;
}
/** GET /admin/customers (deliveries.ops) — user + courier-order aggregates. */
export interface AdminCustomerResponse {
  id: string; phone_e164: string; email: string | null;
  first_name: string | null; last_name: string | null;
  status: string; created_at: string;
  order_count: number; delivered_count: number;
  last_order_at: string | null;
}
/** GET /admin/reports/summary (deliveries.ops) — real aggregates only.
 *  COD outstanding is goods-basis: collected_goods - remitted. */
export interface AdminReportSummary {
  generated_at: string;
  orders_total: number;
  orders_by_status: Record<string, number>;
  orders_by_payment_state: Record<string, number>;
  delivered_count: number;
  delivery_fees_total_pesewas: number;
  delivery_fees_delivered_pesewas: number;
  cod_collected_goods_pesewas: number;
  cod_collected_total_pesewas: number;
  cod_remitted_pesewas: number;
  cod_outstanding_pesewas: number;
  merchants_by_status: Record<string, number>;
  riders_by_status: Record<string, number>;
  customers_count: number;
  claims_by_status: Record<string, number>;
}
export interface LockedCodeItem {
  order_id: string; reference: string; status: string;
  pickup_code_locked_at: string | null; delivery_pin_locked_at: string | null;
  pickup_code_attempts: number; delivery_pin_attempts: number;
}
export interface AdminDeliveryResponse {
  task_id: string; order_id: string | null; reference: string | null;
  status: string; assigned_rider_id: string | null; proof_type: string | null;
  version: number; delivered_at: string | null; returned_at: string | null;
}
export interface WithoutPinItem {
  task_id: string; order_id: string | null; reference: string | null;
  status: string; assigned_rider_id: string | null;
  proof_photo_key: string | null; reason: string | null;
  delivered_at: string | null; disposition: string | null;
  disposition_note: string | null; dispositioned_at: string | null;
}
export interface ContactReveal {
  id: string; task_id: string; order_id: string | null;
  viewer_user_id: string; viewer_role: string; revealed_fields: string;
  created_at: string;
}
export interface ClaimResponse {
  id: string; order_id: string; task_id: string; claimant_user_id: string;
  claim_type: string; status: string; description: string;
  claimed_amount_pesewas: number; declared_value_pesewas: number;
  protection_selected: boolean; protection_fee_pesewas: number;
  cover_cap_pesewas: number; delivery_fee_pesewas: number;
  evidence_photo_keys: string[]; proof_of_value_key: string | null;
  window_anchor_at: string; claim_deadline_at: string; submitted_at: string;
  approved_goods_pesewas: number | null;
  approved_fee_refund_pesewas: number | null;
  approved_total_pesewas: number | null; reserve_draw_pesewas: number;
  platform_shortfall_pesewas: number; approved_at: string | null;
  rejection_reason: string | null; rejected_at: string | null;
  payout_method: string | null; payout_reference: string | null;
  paid_at: string | null; created_at: string; updated_at: string;
}
export interface ReconciliationResponse {
  ledger_total_debit_pesewas: number; ledger_total_credit_pesewas: number;
  ledger_balanced: boolean; account_balances: Record<string, number>;
  provider_clearing_pesewas: number; escrow_held_pesewas: number;
  sender_cod_payable_pesewas: number; rider_earnings_owed_pesewas: number;
  rider_cash_outstanding_pesewas: number;
  customer_receivables_pesewas: number; claims_reserve_pesewas: number;
  open_cod_collections: CodCollectionResponse[];
  overdue_cod_collections: CodCollectionResponse[];
  payment_intents_by_status: Record<string, number>;
}
export interface PayoutBatchResponse {
  id: string; status: string; provider: string;
  provider_reference: string | null; total_gross_pesewas: number;
  total_cash_offset_pesewas: number; total_net_pesewas: number;
  items: Array<{ rider_id: string; gross_pesewas: number;
    cash_offset_pesewas: number; net_pesewas: number; status: string }>;
  paid_at: string | null; created_at: string;
}
export interface RefundResponse {
  id: string; order_id: string; amount_pesewas: number; reason: string;
  status: string; provider_reference: string | null; created_at: string;
}
/** Audit view row (GET /admin/ops/audit-log, deliveries.audit). */
export interface AuditEntry {
  id: string; at: string; actor: string; action: string;
  target: string; detail: string;
}

export interface PricingConfigResponse {
  pricing_version: string; base_fare_pesewas: number; per_km_pesewas: number;
  minimum_fare_pesewas: number; cancel_fee_en_route_pesewas: number;
  wait_free_minutes: number; wait_per_minute_pesewas: number;
  wait_cap_pesewas: number; rider_share_percent: number;
  rider_minimum_pesewas: number; road_factor: number;
  quote_ttl_seconds: number; surge_enabled: boolean;
  surge_multiplier: number; surge_max_multiplier: number;
  dispatch_offer_expiry_seconds: number; dispatch_ring_radii_m: number[];
  dispatch_search_timeout_seconds: number;
  dispatch_location_freshness_seconds: number;
  liability_max_declared_pesewas: number;
  liability_included_cover_pesewas: number;
  liability_protection_rate_bps: number;
  liability_protection_min_pesewas: number;
  liability_protected_max_declared_pesewas: number;
  claim_window_business_days: number;
  claims_reserve_per_order_pesewas: number;
  cod_cash_max_per_order_pesewas: number;
  cod_rider_cash_cap_pesewas: number; cod_remit_deadline_time: string;
  cod_remit_after_cap_hours: number; cod_fee_pesewas: number;
  cod_fee_rider_share_pesewas: number;
  cod_momo_max_per_order_pesewas: number;
  cod_probation_deliveries: number; cod_probation_days: number;
  cod_probation_max_per_order_pesewas: number;
  cod_probation_cash_cap_pesewas: number;
}

export interface AdminApi {
  /** GET /admin/ops/board (deliveries.ops). */
  getBoard(): Promise<AdminBoard>;
  /** GET /admin/ops/dispatch-monitor (deliveries.ops). */
  getDispatchMonitor(): Promise<DispatchMonitor>;
  /** GET /admin/ops/pricing-config (deliveries.ops, read-only). */
  getPricingConfig(): Promise<PricingConfigResponse>;
  listAdminRiders(status?: string): Promise<AdminRiderResponse[]>;
  reviewRider(id: string, action: "approve" | "reject" | "suspend",
    reason: string | null): Promise<AdminRiderResponse>;
  /** GET /admin/merchants (merchants.review). */
  listAdminMerchants(status?: string): Promise<AdminMerchantResponse[]>;
  reviewMerchant(id: string, action: "approve" | "reject" | "suspend",
    reason: string | null): Promise<AdminMerchantResponse>;
  /** GET /admin/customers?q=&limit= (deliveries.ops, limit <= 100). */
  listAdminCustomers(q?: string, limit?: number): Promise<AdminCustomerResponse[]>;
  /** GET /admin/reports/summary (deliveries.ops). */
  getAdminReport(): Promise<AdminReportSummary>;
  listLockedCodes(): Promise<LockedCodeItem[]>;
  unlockCode(orderId: string, codeType: "PICKUP_CODE" | "DELIVERY_PIN",
    reason: string): Promise<{ unlocked: boolean; reference: string }>;
  forceTransition(taskId: string, toStatus: string, reason: string,
    riderId: string | null): Promise<AdminDeliveryResponse>;
  reassign(taskId: string, riderId: string, reason: string,
    custodyNote: string | null): Promise<AdminDeliveryResponse>;
  listWithoutPin(includeDispositioned: boolean): Promise<WithoutPinItem[]>;
  dispositionWithoutPin(taskId: string,
    disposition: "ACCEPTED" | "ESCALATED" | "INVALID_PROOF",
    note: string): Promise<WithoutPinItem>;
  listContactReveals(): Promise<ContactReveal[]>;
  listClaims(status?: string): Promise<ClaimResponse[]>;
  claimAction(id: string, action: "start-review" | "approve" | "reject" | "pay",
    body: Record<string, unknown>): Promise<ClaimResponse>;
  getReconciliation(): Promise<ReconciliationResponse>;
  listCodCollections(): Promise<CodCollectionResponse[]>;
  createPayoutBatch(riderIds: string[] | null): Promise<PayoutBatchResponse>;
  createRefund(orderId: string, amountPesewas: number,
    reason: string): Promise<RefundResponse>;
  /** GET /admin/ops/audit-log (deliveries.audit; viewing audited). */
  listAudit(): Promise<AuditEntry[]>;
  listPaymentIntents(): Promise<PaymentIntentResponse[]>;
  listWebhookEvents(): Promise<WebhookEventResponse[]>;
  reconcilePayments(): Promise<ReconcileResponse>;
  reverifyPayment(intentId: string): Promise<Record<string, unknown>>;
  markPaymentPaid(intentId: string, evidence: string): Promise<PaymentIntentResponse>;
}

/* ---- F5 Bachs payments ---- */
export interface PaymentConfigResponse {
  provider: string; bachs_enabled: boolean; momo_available: boolean;
  cod_cash_available: boolean; bachs_fee_bps: number;
}
export interface PaymentIntentResponse {
  id: string; order_id: string; purpose: string; amount_pesewas: number;
  currency: string; provider: string; provider_reference: string | null;
  status: string; instructions: string | null;
  checkout_url: string | null; checkout_id: string | null;
  estimated_fee_pesewas: number; actual_fee_pesewas: number | null;
  expires_at: string | null; captured_at: string | null; created_at: string;
}
export interface CodMomoCheckoutResponse {
  collection: CodCollectionResponse;
  intent: PaymentIntentResponse | null;
  checkout_url: string | null; amount_pesewas: number;
  goods_pesewas: number; estimated_bachs_fee_pesewas: number;
  sender_payable_after_fee_pesewas: number; settled: boolean;
}
export interface WebhookEventResponse {
  id: string; provider: string; provider_event_id: string;
  event_type: string; payment_intent_id: string | null;
  status: string; created_at: string;
}
export interface ReconcileResponse {
  checked: number; captured: number; closed: number;
  pending_seen: number; stopped: string | null;
}
