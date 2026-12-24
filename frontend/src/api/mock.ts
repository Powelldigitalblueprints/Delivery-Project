/**
 * Mock API — clearly separated sample mode (VITE_USE_MOCKS=true, the
 * dev/preview default). No network, no SMS, no payments, no secrets.
 * Sample OTP is 123456. State lives in memory only and resets on reload.
 * Quote math is the real formula (lib/pricing), so numbers behave honestly.
 */
import { quoteBreakdown, type LatLng } from "../lib/pricing";
import { mockRiderAt } from "../lib/mockRider";
import { ApiError } from "./client";
import type {
  CourierOrderResponse, CourierQuoteCreate, CourierQuoteResponse,
  OfferResponse, RecipientTrackingResponse, SenderTrackingResponse, YenkoPaApi,
} from "./types";

export const MOCK_OTP = "123456";
const delay = (ms = 350) => new Promise((r) => setTimeout(r, ms));
const uuid = () =>
  "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
  });
const pin4 = () => String(Math.floor(1000 + Math.random() * 9000));

export function createMockApi(): YenkoPaApi {
  const quotes = new Map<string, { payload: CourierQuoteCreate; quote: CourierQuoteResponse }>();
  const orders: CourierOrderResponse[] = [];
  let online = false;
  let offer: OfferResponse | null = null;
  // F2 SAMPLE live tracking: simulated rider per tracking token/order.
  // Default sample route Osu -> Labadi; confirmed orders use their own pins.
  interface SimTrip { pickup: LatLng; dropoff: LatLng; startedAt: number }
  const simTrips = new Map<string, SimTrip>();
  const SAMPLE_PICKUP: LatLng = { latitude: 5.556, longitude: -0.182 }; // Osu
  const SAMPLE_DROPOFF: LatLng = { latitude: 5.564, longitude: -0.143 }; // Labadi
  const simTrip = (key: string): SimTrip => {
    let trip = simTrips.get(key);
    if (!trip) {
      trip = { pickup: SAMPLE_PICKUP, dropoff: SAMPLE_DROPOFF, startedAt: Date.now() };
      simTrips.set(key, trip);
    }
    return trip;
  };
  const simTracking = (key: string): RecipientTrackingResponse => {
    const trip = simTrip(key);
    const now = Date.now();
    const rider = mockRiderAt(now - trip.startedAt, trip);
    const timeline = [
      { status: "SEARCHING", at: new Date(trip.startedAt - 12 * 60e3).toISOString() },
      { status: "ASSIGNED", at: new Date(trip.startedAt - 9 * 60e3).toISOString() },
      { status: "PICKED_UP", at: new Date(trip.startedAt - 2 * 60e3).toISOString() },
      { status: "EN_ROUTE", at: new Date(trip.startedAt).toISOString() },
    ];
    if (rider.status === "ARRIVING_DROPOFF" || rider.status === "DELIVERED")
      timeline.push({ status: "ARRIVING_DROPOFF",
        at: new Date(now - 20e3).toISOString() });
    if (rider.status === "DELIVERED")
      timeline.push({ status: "DELIVERED", at: new Date(now - 5e3).toISOString() });
    return {
      reference: orders[0]?.reference ?? "YKP-SAMPLE", status: rider.status,
      is_terminal: rider.isTerminal, dropoff_area: "Labadi", dropoff_city: "Accra",
      rider: { first_name: "Kwame", vehicle_type: "Motorcycle",
        vehicle_colour: "Red", vehicle_registration: "GR-1234-26" },
      position: { latitude: rider.position.latitude,
        longitude: rider.position.longitude, accuracy_m: 18,
        recorded_at: new Date(now - 2e3).toISOString(),
        age_seconds: 2, is_stale: false },
      eta_minutes: rider.etaMinutes, eta_target: "DROPOFF",
      timeline,
      delivered_at: rider.isTerminal ? new Date(now - 5e3).toISOString() : null,
      updated_at: new Date(now).toISOString(),
      // Sample coordinates so the F2 map can draw pickup/dropoff pins.
      // The live backend does not send these yet (see api/types.ts gap).
      pickup: trip.pickup, dropoff: trip.dropoff,
    };
  };

  const sampleOrder = (over: Partial<CourierOrderResponse>): CourierOrderResponse => ({
    id: uuid(), reference: `YKP-${Math.random().toString(36).slice(2, 8).toUpperCase()}`,
    quote_id: uuid(), delivery_task_id: uuid(), status: "SEARCHING",
    payment_method: "COD_CASH", payment_state: "UNPAID",
    delivery_fee_pesewas: 2200, cod_amount_pesewas: 15000, cod_fee_pesewas: 200,
    protection_selected: false, protection_fee_pesewas: 0,
    total_collectable_pesewas: 17400, currency: "GHS", leave_at_door: false,
    pin_sms_enqueued: true, pickup_code: null, delivery_pin: null,
    tracking_token: null, tracking_url: null,
    confirmed_at: new Date().toISOString(), created_at: new Date().toISOString(), ...over,
  });
  orders.push(
    sampleOrder({ status: "EN_ROUTE", payment_method: "COD_MOMO", cod_fee_pesewas: 0, total_collectable_pesewas: 15000 }),
    sampleOrder({ status: "DELIVERED", payment_method: "MOMO_PREPAID", payment_state: "PAID", cod_amount_pesewas: 0, cod_fee_pesewas: 0, total_collectable_pesewas: 0 }),
  );

  return {
    mode: "mock",
    async register() { await delay(); return { message: `SAMPLE: enter OTP ${MOCK_OTP} (no SMS sent in mock mode).` }; },
    async verifyPhone(_phone, code) {
      await delay();
      if (code !== MOCK_OTP) throw new ApiError(400, `SAMPLE: use OTP ${MOCK_OTP}.`);
      return { message: "Phone verified (sample)." };
    },
    async login(phone) {
      await delay();
      const now = Date.now();
      return { access_token: "mock-access-token", refresh_token: "mock-refresh-token",
        token_type: "bearer", access_expires_at: new Date(now + 3600e3).toISOString(),
        refresh_expires_at: new Date(now + 30 * 86400e3).toISOString() };
      void phone;
    },
    async me() { await delay(120); return { id: uuid(), phone_e164: "+233200000000", email: null, status: "ACTIVE" }; },
    async createQuote(payload) {
      await delay();
      const b = quoteBreakdown({
        pickup: payload.pickup, dropoff: payload.dropoff,
        paymentMethod: payload.payment_method,
        deliveryFeePayer: payload.delivery_fee_payer ?? "RECIPIENT",
        codAmountPesewas: payload.cod_amount_pesewas,
        declaredValuePesewas: payload.package.declared_value_pesewas,
        protectionSelected: payload.declared_value_protection,
      });
      const now = new Date();
      const quote: CourierQuoteResponse = {
        id: uuid(), status: "QUOTED", distance_m: b.distanceM,
        straight_line_m: b.straightLineM, distance_source: "HAVERSINE_ROAD_FACTOR",
        delivery_fee_pesewas: b.deliveryFeePesewas,
        rider_earnings_estimate_pesewas: b.riderEarningsEstimatePesewas,
        cod_amount_pesewas: b.codAmountPesewas, cod_fee_pesewas: b.codFeePesewas,
        protection_selected: b.protectionSelected,
        protection_fee_pesewas: b.protectionFeePesewas,
        total_collectable_pesewas: b.totalCollectablePesewas, currency: "GHS",
        payment_method: payload.payment_method,
        delivery_fee_payer: payload.delivery_fee_payer ?? "RECIPIENT",
        pricing_snapshot: { version: "aggressive-v1", mock: true },
        quoted_at: now.toISOString(),
        expires_at: new Date(now.getTime() + 600e3).toISOString(),
        eta_min_minutes: b.etaMinMinutes, eta_max_minutes: b.etaMaxMinutes,
        cod_momo_sender_fee_pesewas: b.codMomoSenderFeePesewas,
      };
      quotes.set(quote.id, { payload, quote });
      return quote;
    },
    async confirmOrder(quoteId) {
      await delay(500);
      const entry = quotes.get(quoteId);
      if (!entry) throw new ApiError(404, "Quote expired. Get a fresh quote.");
      const { quote } = entry;
      const token = `sample-${Math.random().toString(36).slice(2, 10)}`;
      const order = sampleOrder({
        quote_id: quote.id, status: "SEARCHING",
        payment_method: quote.payment_method,
        payment_state: quote.payment_method === "MOMO_PREPAID" ? "PENDING" : "UNPAID",
        delivery_fee_pesewas: quote.delivery_fee_pesewas,
        cod_amount_pesewas: quote.cod_amount_pesewas,
        cod_fee_pesewas: quote.cod_fee_pesewas,
        protection_selected: quote.protection_selected,
        protection_fee_pesewas: quote.protection_fee_pesewas,
        total_collectable_pesewas: quote.total_collectable_pesewas,
        // Shown once here, exactly like the backend confirm response.
        pickup_code: pin4(), delivery_pin: pin4(),
        tracking_token: token, tracking_url: `/t/${token}`,
      });
      orders.unshift(order);
      simTrips.set(token, {
        pickup: { latitude: entry.payload.pickup.latitude,
          longitude: entry.payload.pickup.longitude },
        dropoff: { latitude: entry.payload.dropoff.latitude,
          longitude: entry.payload.dropoff.longitude },
        startedAt: Date.now(),
      });
      simTrips.set(order.id, simTrips.get(token)!);
      return order;
    },
    async listOrders() { await delay(200); return [...orders]; },
    async getTracking(token): Promise<RecipientTrackingResponse> {
      await delay(250);
      if (!token || token === "expired")
        throw new ApiError(404, "This tracking link has expired or is not valid.");
      return simTracking(token);
    },
    async getSenderTracking(orderId): Promise<SenderTrackingResponse> {
      await delay(250);
      const order = orders.find((o) => o.id === orderId) ?? orders[0];
      return {
        ...simTracking(orderId),
        order_id: order?.id ?? orderId,
        task_id: order?.delivery_task_id ?? "sample-task",
        pickup_area: "Osu", pickup_city: "Accra",
        proof_type: null, share_link_expires_at: null,
      };
    },
    async setAvailability(isOnline) {
      await delay(200); online = isOnline;
      if (online && !offer) {
        const now = new Date();
        offer = { id: uuid(), task_id: uuid(), status: "OFFERED", ring_m: 1500,
          distance_to_pickup_m: 900, pickup_area: "Osu", dropoff_area: "Labadi",
          trip_distance_m: 4600, delivery_fee_pesewas: 1920,
          rider_earnings_estimate_pesewas: 1632, cod_amount_pesewas: 15000,
          currency: "GHS", offered_at: now.toISOString(),
          expires_at: new Date(now.getTime() + 25e3).toISOString() };
      }
      if (!online) offer = null;
      return { rider_id: uuid(), is_online: online,
        online_since: online ? new Date().toISOString() : null,
        last_latitude: 5.556, last_longitude: -0.182,
        last_location_at: new Date().toISOString() };
    },
    async listOffers() { await delay(150); return offer && online ? [offer] : []; },
    async respondToOffer(_id, accept) {
      await delay(200);
      if (!offer) throw new ApiError(404, "Offer expired.");
      const done = { ...offer, status: accept ? "ACCEPTED" : "DECLINED" };
      offer = null;
      return done;
    },
  };
}
