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
  EarningsHistoryEntry, JobResponse, OfferResponse,
  RecipientTrackingResponse, RiderDocumentResponse, RiderProfileResponse,
  RiderVehicleResponse, SenderTrackingResponse, YenkoPaApi,
} from "./types";

export const MOCK_OTP = "123456";
/** SAMPLE rider codes so the full job can be simulated end to end. */
export const MOCK_PICKUP_CODE = "2468";
export const MOCK_DELIVERY_PIN = "1357";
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
  /* F3 SAMPLE rider job simulation (mirrors backend state machine). */
  let offersServed = 0;
  let job: JobResponse | null = null;
  let pickupAttempts = 0;
  let pinAttempts = 0;
  let codOutstanding = 32000; // GH₵320 already held (SAMPLE)
  let earningsOwed = 8460;
  let completedDeliveries = 23;
  const vehicles: RiderVehicleResponse[] = [{
    id: uuid(), rider_id: "sample-rider", vehicle_type: "MOTORCYCLE",
    make: "Honda", model: "XR150", colour: "Red",
    registration_number: "GR-1234-26", is_active: true,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  }];
  const documents: RiderDocumentResponse[] = [{
    id: uuid(), rider_id: "sample-rider", document_type: "GOVERNMENT_ID",
    original_filename: "ghana-card.jpg", mime_type: "image/jpeg",
    expires_on: null, status: "APPROVED", review_note: null,
    reviewed_at: new Date().toISOString(),
    created_at: new Date().toISOString(),
  }];
  const profile: RiderProfileResponse = {
    id: "sample-rider", user_id: uuid(), first_name: "Kwame",
    last_name: "Mensah", date_of_birth: "1998-04-12",
    emergency_contact_name: "Ama Mensah",
    emergency_contact_phone_e164: "+233200000001", status: "APPROVED",
    rejection_reason: null, reviewed_at: new Date().toISOString(),
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  const history: EarningsHistoryEntry[] = [
    { taskId: uuid(), reference: "YKP-SAMPLE1",
      completedAt: new Date(Date.now() - 2 * 3600e3).toISOString(),
      earningsPesewas: 1632, codCollectedPesewas: 17120 },
    { taskId: uuid(), reference: "YKP-SAMPLE2",
      completedAt: new Date(Date.now() - 5 * 3600e3).toISOString(),
      earningsPesewas: 1400, codCollectedPesewas: 0 },
    { taskId: uuid(), reference: "YKP-SAMPLE3",
      completedAt: new Date(Date.now() - 26 * 3600e3).toISOString(),
      earningsPesewas: 2210, codCollectedPesewas: 9800 },
  ];
  const makeOffer = (): OfferResponse => {
    const now = new Date();
    offersServed++;
    return { id: uuid(), task_id: uuid(), status: "OFFERED", ring_m: 2000,
      distance_to_pickup_m: 900, pickup_area: "Osu", dropoff_area: "Labadi",
      trip_distance_m: 4600, delivery_fee_pesewas: 1920,
      rider_earnings_estimate_pesewas: 1632, cod_amount_pesewas: 15000,
      currency: "GHS", offered_at: now.toISOString(),
      expires_at: new Date(now.getTime() + 25e3).toISOString() };
  };
  const makeJob = (taskId: string): JobResponse => ({
    task_id: taskId, order_id: uuid(), reference: "YKP-SAMPLE",
    status: "ASSIGNED", proof_type: null, payment_method: "COD_CASH",
    payment_state: "UNPAID", delivery_fee_pesewas: 1920,
    cod_amount_pesewas: 15000, cod_fee_pesewas: 200,
    total_collectable_pesewas: 17120, currency: "GHS",
    package_category: "PARCEL", package_description: "SAMPLE shoes",
    package_weight_kg: 1, package_size_band: "SMALL", package_fragile: false,
    leave_at_door: false, leave_at_door_instruction: null,
    sender: { name: "Ama (SAMPLE)", phone_e164: "+233200000002",
      address_text: "Shop 4, Oxford Street", area: "Osu", city: "Accra",
      landmark: "Near station", ghana_post_gps: null,
      latitude: 5.556, longitude: -0.182 },
    recipient: { name: "Kofi (SAMPLE)", phone_e164: "+233200000003",
      address_text: "House 2, Beach Road", area: "Labadi", city: "Accra",
      landmark: "Near beach road", ghana_post_gps: "GA-123-4567",
      latitude: 5.564, longitude: -0.143 },
    cancel_fee_pesewas: 0, cancel_fee_state: "NONE",
    assigned_at: new Date().toISOString(), picked_up_at: null,
    delivered_at: null,
  });
  const requireJob = (taskId: string): JobResponse => {
    if (!job || job.task_id !== taskId)
      throw new ApiError(404, "Delivery job not found", "JOB_NOT_FOUND");
    return job;
  };
  const checkCode = (given: string, expected: string,
    get: () => number, set: (n: number) => void, mismatchCode: string) => {
    if (get() >= 5)
      throw new ApiError(423, "Too many wrong attempts; contact support to unlock",
        "CODE_LOCKED");
    if (given !== expected) {
      const n = get() + 1; set(n);
      throw new ApiError(422, `Code does not match (attempt ${n} of 5)`,
        mismatchCode);
    }
  };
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
      await delay(120); online = isOnline;
      if (online && !offer && !job) offer = makeOffer();
      if (!online) offer = null;
      return { rider_id: profile.id, is_online: online,
        online_since: online ? new Date().toISOString() : null,
        last_latitude: 5.556, last_longitude: -0.182,
        last_location_at: new Date().toISOString() };
    },
    async listOffers() {
      await delay(80);
      if (offer && new Date(offer.expires_at).getTime() <= Date.now()) {
        // D5 expiry: cascade to next rider; SAMPLE serves one more offer.
        offer = online && !job && offersServed < 2 ? makeOffer() : null;
      }
      return offer && online ? [offer] : [];
    },
    async respondToOffer(_id, accept) {
      await delay(120);
      if (!offer) throw new ApiError(409, "This offer has expired", "OFFER_EXPIRED");
      if (new Date(offer.expires_at).getTime() <= Date.now()) {
        offer = null;
        throw new ApiError(409, "This offer has expired", "OFFER_EXPIRED");
      }
      const done = { ...offer, status: accept ? "ACCEPTED" : "DECLINED" };
      offer = null;
      if (accept) { job = makeJob(done.task_id); pickupAttempts = 0; pinAttempts = 0; }
      else if (online && offersServed < 2) offer = makeOffer();
      return done;
    },
    /* F3 SAMPLE rider */
    async getRiderProfile() { await delay(80); return { ...profile }; },
    async applyAsRider(payload) {
      await delay(120);
      Object.assign(profile, payload, { status: "PENDING" });
      return { ...profile };
    },
    async listVehicles() { await delay(80); return [...vehicles]; },
    async addVehicle(payload) {
      await delay(120);
      const v: RiderVehicleResponse = { ...payload, id: uuid(),
        rider_id: profile.id, is_active: true,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString() };
      vehicles.push(v); return v;
    },
    async listDocuments() { await delay(80); return [...documents]; },
    async submitDocument(payload) {
      await delay(120);
      const d: RiderDocumentResponse = { id: uuid(), rider_id: profile.id,
        document_type: payload.document_type,
        original_filename: payload.original_filename,
        mime_type: payload.mime_type, expires_on: payload.expires_on,
        status: "PENDING", review_note: null, reviewed_at: null,
        created_at: new Date().toISOString() };
      documents.unshift(d); return d;
    },
    async postLocation(latitude, longitude) {
      await delay(40);
      return { rider_id: profile.id, is_online: online,
        online_since: online ? new Date().toISOString() : null,
        last_latitude: latitude, last_longitude: longitude,
        last_location_at: new Date().toISOString() };
    },
    async getJob(taskId) {
      await delay(80);
      const j = requireJob(taskId);
      // SAMPLE: sender instructs return shortly after unable-to-deliver.
      if (j.status === "UNABLE_TO_DELIVER") j.status = "RETURNING";
      return { ...j };
    },
    async arrivePickup(taskId) {
      await delay(80); const j = requireJob(taskId);
      j.status = "ARRIVING_PICKUP"; return { ...j };
    },
    async confirmPickup(taskId, code) {
      await delay(80); const j = requireJob(taskId);
      checkCode(code, MOCK_PICKUP_CODE, () => pickupAttempts,
        (n) => { pickupAttempts = n; }, "PICKUP_CODE_MISMATCH");
      j.status = "PICKED_UP"; j.picked_up_at = new Date().toISOString();
      return { ...j };
    },
    async depart(taskId) {
      await delay(80); const j = requireJob(taskId);
      j.status = "EN_ROUTE"; return { ...j };
    },
    async arriveDropoff(taskId) {
      await delay(80); const j = requireJob(taskId);
      j.status = "ARRIVING_DROPOFF"; return { ...j };
    },
    async completeDelivery(taskId, payload) {
      await delay(120); const j = requireJob(taskId);
      if (payload.pin != null) {
        checkCode(payload.pin, MOCK_DELIVERY_PIN, () => pinAttempts,
          (n) => { pinAttempts = n; }, "CODE_MISMATCH");
        j.proof_type = "PIN";
      } else {
        if (!payload.without_pin_reason?.trim() || !payload.proof_photo_key)
          throw new ApiError(422,
            "Delivering without PIN requires a reason and a proof photo");
        j.proof_type = "WITHOUT_PIN"; // flagged for review (D10)
      }
      if (j.payment_method.startsWith("COD")) {
        if (payload.cod_collected_pesewas == null)
          throw new ApiError(409,
            "Record the COD collection before completing delivery",
            "COD_COLLECTION_REQUIRED");
        if (payload.cod_collected_pesewas !== j.total_collectable_pesewas)
          throw new ApiError(422,
            `COD collection must be exactly ${j.total_collectable_pesewas} pesewas`);
        if ((payload.cod_collection_method ?? "CASH") === "CASH")
          codOutstanding += j.cod_amount_pesewas;
      }
      j.status = "DELIVERED"; j.delivered_at = new Date().toISOString();
      j.payment_state = "COLLECTED";
      earningsOwed += 1632; completedDeliveries++;
      history.unshift({ taskId: j.task_id, reference: j.reference,
        completedAt: j.delivered_at, earningsPesewas: 1632,
        codCollectedPesewas: j.total_collectable_pesewas });
      const done = { ...j }; job = null; return done;
    },
    async unableToDeliver(taskId, reason, contactAttempts) {
      await delay(80); const j = requireJob(taskId);
      if (reason.trim().length < 3 || contactAttempts < 1)
        throw new ApiError(422,
          "Log at least one contact attempt before unable-to-deliver");
      // SAMPLE: 5-minute wait fast-forwarded in mock mode.
      j.status = "UNABLE_TO_DELIVER"; return { ...j };
    },
    async returnComplete(taskId, code) {
      await delay(80); const j = requireJob(taskId);
      checkCode(code, MOCK_PICKUP_CODE, () => pickupAttempts,
        (n) => { pickupAttempts = n; }, "PICKUP_CODE_MISMATCH");
      j.status = "RETURNED"; j.proof_type = "RETURN_CODE";
      const done = { ...j }; job = null; return done;
    },
    async getEarnings() {
      await delay(80);
      return { rider_id: profile.id, earnings_owed_pesewas: earningsOwed,
        fee_cash_held_pesewas: 2120,
        cod_cash_outstanding_pesewas: codOutstanding,
        cod_cash_cap_pesewas: 100000, cod_max_per_order_pesewas: 50000,
        cod_on_probation: false, cod_overdue_pesewas: 0,
        completed_deliveries: completedDeliveries };
    },
    async recordRemittance(amountPesewas, method, reference) {
      await delay(120);
      codOutstanding = Math.max(0, codOutstanding - amountPesewas);
      return { id: uuid(), rider_id: profile.id,
        amount_pesewas: amountPesewas, method, reference,
        outstanding_after_pesewas: codOutstanding,
        created_at: new Date().toISOString() };
    },
    async getEarningsHistory() { await delay(80); return [...history]; },
    async uploadProofPhoto(fileName) {
      await delay(80);
      return `sample/proof/${Date.now()}-${fileName.replace(/[^a-z0-9.]+/gi, "-")}`;
    },
  };
}
