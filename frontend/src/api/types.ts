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
export type { DeliveryFeePayer, PaymentMethod };

export interface TokenResponse {
  access_token: string; refresh_token: string; token_type: string;
  access_expires_at: string; refresh_expires_at: string;
}
export interface UserResponse { id: string; phone_e164: string; email: string | null; status: string }
export interface MessageResponse { message: string }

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
  rider_earnings_estimate_pesewas: number; cod_amount_pesewas: number;
  cod_fee_pesewas: number; protection_selected: boolean;
  protection_fee_pesewas: number; total_collectable_pesewas: number;
  currency: string; payment_method: string; delivery_fee_payer: string;
  pricing_snapshot: Record<string, unknown>; quoted_at: string; expires_at: string;
  /** Frontend-only estimate: backend quote carries no ETA field yet. */
  eta_min_minutes?: number; eta_max_minutes?: number;
  /** Frontend-only: sender-borne 1.95% COD-MoMo fee (F-D4), not in totals. */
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
}
/** Coordinates the tracking map can draw when present. CONTRACT GAP (F2):
 *  the backend tracking responses do not send pickup/dropoff coordinates
 *  yet (exposure discipline — recipient view is area/city only), nor a
 *  task_id the recipient could open the WebSocket with. These optional
 *  fields let the UI light up when the backend adds them; mock mode
 *  provides sample coordinates so the map UX is demonstrable. */
export interface TrackingPoint { latitude: number; longitude: number }

export interface RecipientTrackingResponse {
  reference: string; status: string; is_terminal: boolean;
  dropoff_area: string; dropoff_city: string;
  rider: { first_name: string; vehicle_type: string | null;
    vehicle_colour: string | null; vehicle_registration: string | null } | null;
  position: { latitude: number; longitude: number; accuracy_m: number | null;
    recorded_at: string; age_seconds: number; is_stale: boolean } | null;
  eta_minutes: number | null; eta_target: string | null;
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

/** The surface every page uses. Mock and live implementations both satisfy it. */
export interface YenkoPaApi {
  readonly mode: "mock" | "live";
  register(phone: string, password: string): Promise<MessageResponse>;
  verifyPhone(phone: string, code: string): Promise<MessageResponse>;
  login(phone: string, password: string): Promise<TokenResponse>;
  me(): Promise<UserResponse>;
  createQuote(payload: CourierQuoteCreate): Promise<CourierQuoteResponse>;
  confirmOrder(quoteId: string, idempotencyKey: string): Promise<CourierOrderResponse>;
  listOrders(): Promise<CourierOrderResponse[]>;
  getTracking(token: string): Promise<RecipientTrackingResponse>;
  getSenderTracking(orderId: string): Promise<SenderTrackingResponse>;
  setAvailability(isOnline: boolean): Promise<AvailabilityResponse>;
  listOffers(): Promise<OfferResponse[]>;
  respondToOffer(offerId: string, accept: boolean): Promise<OfferResponse>;
}
