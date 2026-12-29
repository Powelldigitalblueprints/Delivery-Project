/**
 * Mock API — clearly separated sample mode (dev server +
 * VITE_USE_MOCKS=true explicit opt-in only; fail-closed in production). No network, no SMS, no payments, no secrets.
 * Sample OTP is 123456. State lives in memory only and resets on reload.
 * Quote math is the real formula (lib/pricing), so numbers behave honestly.
 */
import { quoteBreakdown, type LatLng } from "../lib/pricing";
import { mockRiderAt } from "../lib/mockRider";
import { ApiError } from "./client";
import type {
  AdminBoard, AdminCustomerResponse, AdminMerchantResponse,
  AdminReportSummary, AdminRiderResponse, AuditEntry, ClaimResponse,
  CodCollectionResponse, ContactReveal, CourierOrderResponse,
  CourierQuoteCreate, CourierQuoteResponse, EarningsHistoryEntry,
  JobResponse, LockedCodeItem, OfferResponse, RecipientTrackingResponse,
  RiderDocumentResponse, RiderProfileResponse, RiderVehicleResponse,
  MerchantBranch, MerchantProfile,
  SenderTrackingResponse, WithoutPinItem, YenkoPaApi,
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
  /* Phase 5 SAMPLE merchant (mock mode only, in-memory). */
  let merchant: MerchantProfile | null = null;
  const branches: MerchantBranch[] = [];
  const mkBranch = (name: string, address: string, area: string, city: string): MerchantBranch => ({
    id: uuid(), merchant_id: merchant?.id ?? "sample-merchant", name,
    contact_phone_e164: null, address_line_1: address, address_line_2: null,
    area, city, region: "Greater Accra", country_code: "GH",
    latitude: null, longitude: null, place_id: null, opening_hours_note: null,
    is_active: true, created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  });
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
    rating_average: null, rating_count: 0,
  };
  const ratings = new Map<string, import("./types").RatingResponse>();
  // SAMPLE saved addresses: in-memory only, gone on reload. The UI
  // labels mock mode as sample, so nothing here pretends to sync.
  const savedAddresses = new Map<string, import("./types").CustomerAddress>();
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
    pickup_code_attempts: 0, delivery_pin_attempts: 0,
    pickup_code_locked_at: null, delivery_pin_locked_at: null,
    code_max_attempts: 5, arriving_pickup_at: null,
    arriving_dropoff_at: null, unable_at: null, returning_at: null,
    returned_at: null, cod_collection_status: null,
    cod_collected_pesewas: null, cod_outstanding_pesewas: null,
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
      // SAMPLE rider card: rating shown, no photo (initial fallback),
      // and never a phone number in the tracking payload (D7).
      rider: { first_name: "Kwame", vehicle_type: "Motorcycle",
        vehicle_colour: "Red", vehicle_registration: "GR-1234-26",
        rating_average: 4.8, rating_count: 23,
        photo_url: null, photo_url_expires_at: null },
      position: { latitude: rider.position.latitude,
        longitude: rider.position.longitude, accuracy_m: 18,
        recorded_at: new Date(now - 2e3).toISOString(),
        age_seconds: 2, is_stale: false },
      eta_minutes: rider.etaMinutes, eta_target: "DROPOFF",
      eta_source: "STRAIGHT_LINE_ESTIMATE", eta_distance_m: null,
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

  /* ---- F4 SAMPLE admin state (rich, labelled; resets on reload) ---- */
  const ago = (min: number) => new Date(Date.now() - min * 60e3).toISOString();
  const adminRiders: AdminRiderResponse[] = [
    { ...profile, id: "rider-kwame", first_name: "Kwame", last_name: "Mensah",
      status: "APPROVED", reviewed_by: "sample-admin", suspension_effects: null },
    { ...profile, id: "rider-efua", first_name: "Efua", last_name: "Owusu",
      status: "PENDING", reviewed_by: null, suspension_effects: null,
      created_at: ago(180) },
    { ...profile, id: "rider-yaw", first_name: "Yaw", last_name: "Boateng",
      status: "APPROVED", reviewed_by: "sample-admin", suspension_effects: null },
    { ...profile, id: "rider-akos", first_name: "Akosua", last_name: "Frimpong",
      status: "SUSPENDED", reviewed_by: "sample-admin",
      rejection_reason: "SAMPLE: repeated late pickups", suspension_effects: null },
  ];
  const adminMerchants: AdminMerchantResponse[] = [
    { id: "merchant-accra-goods", owner_user_id: "sample-owner-1",
      legal_name: "Accra Goods Ltd (SAMPLE)", display_name: "Accra Goods",
      business_type: "RETAIL", registration_number: null,
      tax_identification_number: null, contact_email: null,
      contact_phone_e164: "+233200000031", description: null,
      status: "PENDING", rejection_reason: null, reviewed_at: null,
      reviewed_by: null, created_at: ago(240), updated_at: ago(240) },
    { id: "merchant-osu-pharmacy", owner_user_id: "sample-owner-2",
      legal_name: "Osu Pharmacy Ltd (SAMPLE)", display_name: "Osu Pharmacy",
      business_type: "PHARMACY", registration_number: null,
      tax_identification_number: null, contact_email: null,
      contact_phone_e164: "+233200000032", description: null,
      status: "APPROVED", rejection_reason: null, reviewed_at: ago(60 * 30),
      reviewed_by: "sample-admin", created_at: ago(60 * 50),
      updated_at: ago(60 * 30) },
    { id: "merchant-labadi-foods", owner_user_id: "sample-owner-3",
      legal_name: "Labadi Foods Ltd (SAMPLE)", display_name: "Labadi Foods",
      business_type: "RESTAURANT", registration_number: null,
      tax_identification_number: null, contact_email: null,
      contact_phone_e164: "+233200000033", description: null,
      status: "SUSPENDED", rejection_reason: "SAMPLE: repeated late handovers",
      reviewed_at: ago(60 * 12), reviewed_by: "sample-admin",
      created_at: ago(60 * 90), updated_at: ago(60 * 12) },
  ];
  const adminCustomers: AdminCustomerResponse[] = [
    { id: "sample-customer-ama", phone_e164: "+233200000041",
      email: "ama.sample@example.com", first_name: "Ama",
      last_name: "Serwaa", status: "ACTIVE", created_at: ago(60 * 24 * 20),
      order_count: 9, delivered_count: 8, last_order_at: ago(60 * 5) },
    { id: "sample-customer-kofi", phone_e164: "+233200000042",
      email: null, first_name: "Kofi", last_name: "Boateng",
      status: "ACTIVE", created_at: ago(60 * 24 * 6),
      order_count: 2, delivered_count: 1, last_order_at: ago(60 * 26) },
    { id: "sample-customer-new", phone_e164: "+233200000043",
      email: null, first_name: null, last_name: null,
      status: "ACTIVE", created_at: ago(45),
      order_count: 0, delivered_count: 0, last_order_at: null },
  ];
  const board: AdminBoard = {
    generatedAt: new Date().toISOString(),
    riders: [
      { riderId: "rider-kwame", name: "Kwame Mensah", status: "APPROVED",
        isOnline: true, latitude: 5.56, longitude: -0.17,
        lastLocationAt: ago(0.2), activeTaskReference: "YKP-8F3K2",
        codOutstandingPesewas: 32000, codCapPesewas: 100000,
        documents: [{ type: "GOVERNMENT_ID", status: "APPROVED", expiresOn: null },
          { type: "DRIVERS_LICENCE", status: "APPROVED", expiresOn: "2027-03-01" },
          { type: "VEHICLE_INSURANCE", status: "PENDING", expiresOn: "2026-12-31" }] },
      { riderId: "rider-yaw", name: "Yaw Boateng", status: "APPROVED",
        isOnline: true, latitude: 5.585, longitude: -0.19,
        lastLocationAt: ago(3), activeTaskReference: null,
        codOutstandingPesewas: 96500, codCapPesewas: 100000,
        documents: [{ type: "GOVERNMENT_ID", status: "APPROVED", expiresOn: null },
          { type: "DRIVERS_LICENCE", status: "PENDING", expiresOn: null }] },
      { riderId: "rider-efua", name: "Efua Owusu", status: "PENDING",
        isOnline: false, latitude: null, longitude: null, lastLocationAt: null,
        activeTaskReference: null, codOutstandingPesewas: 0,
        codCapPesewas: 100000,
        documents: [{ type: "GOVERNMENT_ID", status: "PENDING", expiresOn: null }] },
    ],
    tasks: [
      { taskId: "task-1", orderId: "order-1", reference: "YKP-8F3K2",
        status: "EN_ROUTE", riderId: "rider-kwame", riderName: "Kwame Mensah",
        pickupArea: "Osu", dropoffArea: "Labadi",
        pickup: { latitude: 5.556, longitude: -0.182 },
        dropoff: { latitude: 5.564, longitude: -0.143 },
        paymentMethod: "COD_CASH", codAmountPesewas: 15000,
        deliveryFeePesewas: 1920, declaredValuePesewas: 15000,
        protectionSelected: false, createdAt: ago(24), updatedAt: ago(4),
        timeline: [{ status: "SEARCHING", at: ago(24) },
          { status: "ASSIGNED", at: ago(21), note: "Kwame accepted ring 2km" },
          { status: "PICKED_UP", at: ago(12) }, { status: "EN_ROUTE", at: ago(11) }] },
      { taskId: "task-2", orderId: "order-2", reference: "YKP-9Q7M1",
        status: "SEARCHING", riderId: null, riderName: null,
        pickupArea: "Cantonments", dropoffArea: "Airport Residential",
        pickup: { latitude: 5.583, longitude: -0.178 },
        dropoff: { latitude: 5.6, longitude: -0.17 },
        paymentMethod: "COD_MOMO", codAmountPesewas: 42000,
        deliveryFeePesewas: 1600, declaredValuePesewas: 42000,
        protectionSelected: true, createdAt: ago(9), updatedAt: ago(9),
        timeline: [{ status: "SEARCHING", at: ago(9),
          note: "2 offers expired, ring widened to 4km" }] },
      { taskId: "task-3", orderId: "order-3", reference: "YKP-4D2P8",
        status: "ARRIVING_DROPOFF", riderId: "rider-yaw",
        riderName: "Yaw Boateng", pickupArea: "Labadi",
        dropoffArea: "Osu", pickup: { latitude: 5.564, longitude: -0.143 },
        dropoff: { latitude: 5.556, longitude: -0.182 },
        paymentMethod: "MOMO_PREPAID", codAmountPesewas: 0,
        deliveryFeePesewas: 1920, declaredValuePesewas: 8000,
        protectionSelected: false, createdAt: ago(70), updatedAt: ago(52),
        timeline: [{ status: "SEARCHING", at: ago(70) },
          { status: "ASSIGNED", at: ago(66) }, { status: "PICKED_UP", at: ago(55) },
          { status: "ARRIVING_DROPOFF", at: ago(52),
            note: "Recipient not answering (SAMPLE)" }] },
    ],
    offers: [
      { offerId: "offer-1", taskId: "task-2", reference: "YKP-9Q7M1",
        riderName: "Yaw Boateng", status: "OFFERED", ringM: 4000,
        offeredAt: ago(0.2), expiresAt: new Date(Date.now() + 13e3).toISOString(),
        distanceToPickupM: 2100 },
      { offerId: "offer-0", taskId: "task-2", reference: "YKP-9Q7M1",
        riderName: "Kwame Mensah", status: "EXPIRED", ringM: 2000,
        offeredAt: ago(2), expiresAt: ago(1.6), distanceToPickupM: 900 },
    ],
  };
  let locked: LockedCodeItem[] = [{ order_id: "order-3",
    reference: "YKP-4D2P8", status: "ARRIVING_DROPOFF",
    pickup_code_locked_at: null, delivery_pin_locked_at: ago(6),
    pickup_code_attempts: 1, delivery_pin_attempts: 5 }];
  let withoutPin: WithoutPinItem[] = [{ task_id: "task-9",
    order_id: "order-9", reference: "YKP-2X5N7", status: "DELIVERED",
    assigned_rider_id: "rider-kwame",
    proof_photo_key: "sample/proof/door.jpg",
    reason: "Recipient phone dead; left with security (SAMPLE)",
    delivered_at: ago(95), disposition: null, disposition_note: null,
    dispositioned_at: null }];
  const reveals: ContactReveal[] = [{ id: uuid(), task_id: "task-1",
    order_id: "order-1", viewer_user_id: "rider-kwame-user",
    viewer_role: "RIDER", revealed_fields: "sender_phone,recipient_phone",
    created_at: ago(21) }];
  const claims: ClaimResponse[] = [{
    id: "claim-1", order_id: "order-8", task_id: "task-8",
    claimant_user_id: "sample-customer", claim_type: "DAMAGE",
    status: "SUBMITTED", description: "SAMPLE: cracked screen on delivery",
    claimed_amount_pesewas: 38000, declared_value_pesewas: 40000,
    protection_selected: false, protection_fee_pesewas: 0,
    cover_cap_pesewas: 25000, delivery_fee_pesewas: 2200,
    evidence_photo_keys: ["sample/evidence/crack.jpg"],
    proof_of_value_key: "sample/evidence/receipt.jpg",
    window_anchor_at: ago(60 * 30),
    claim_deadline_at: new Date(Date.now() + 2 * 86400e3).toISOString(),
    submitted_at: ago(60 * 5), approved_goods_pesewas: null,
    approved_fee_refund_pesewas: null, approved_total_pesewas: null,
    reserve_draw_pesewas: 0, platform_shortfall_pesewas: 0,
    approved_at: null, rejection_reason: null, rejected_at: null,
    payout_method: null, payout_reference: null, paid_at: null,
    created_at: ago(60 * 5), updated_at: ago(60 * 5) }];
  const collections: CodCollectionResponse[] = [
    { id: uuid(), order_id: "order-7", task_id: "task-7",
      rider_id: "rider-yaw", method: "CASH", status: "COLLECTED",
      expected_goods_pesewas: 46500, expected_fee_pesewas: 1920,
      expected_cod_fee_pesewas: 200, expected_total_pesewas: 48620,
      collected_total_pesewas: 48620, collected_goods_pesewas: 46500,
      remitted_pesewas: 0, outstanding_pesewas: 46500, reference: null,
      collected_at: ago(60 * 26), remit_due_at: ago(60 * 4) },
    { id: uuid(), order_id: "order-6", task_id: "task-6",
      rider_id: "rider-kwame", method: "CASH", status: "PARTIALLY_REMITTED",
      expected_goods_pesewas: 32000, expected_fee_pesewas: 1600,
      expected_cod_fee_pesewas: 200, expected_total_pesewas: 33800,
      collected_total_pesewas: 33800, collected_goods_pesewas: 32000,
      remitted_pesewas: 0, outstanding_pesewas: 32000, reference: null,
      collected_at: ago(180), remit_due_at: new Date(Date.now() + 5 * 3600e3).toISOString() },
  ];
  const audit: AuditEntry[] = [
    { id: uuid(), at: ago(21), actor: "rider Kwame (SAMPLE)",
      action: "CONTACT_REVEAL", target: "YKP-8F3K2",
      detail: "sender_phone, recipient_phone revealed after assignment (D7)" },
    { id: uuid(), at: ago(60 * 3), actor: "admin (SAMPLE)",
      action: "RIDER_APPROVE", target: "Yaw Boateng", detail: "Approved" },
  ];
  const auditPush = (action: string, target: string, detail: string) =>
    audit.unshift({ id: uuid(), at: new Date().toISOString(),
      actor: "admin (SAMPLE)", action, target, detail });

  const makeQuote = (payload: CourierQuoteCreate): CourierQuoteResponse => {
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
      eta_minutes: null, eta_source: null,
      eta_min_minutes: b.etaMinMinutes, eta_max_minutes: b.etaMaxMinutes,
      cod_momo_sender_fee_pesewas: b.codMomoSenderFeePesewas,
    };
    quotes.set(quote.id, { payload, quote });
    return quote;
  };

  return {
    mode: "mock",
    async updateProfileName() { await delay(); return {}; },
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
    async logout() { await delay(50); },
    async requestPasswordReset() { await delay();
      return { message: `SAMPLE: enter OTP ${MOCK_OTP} (no SMS sent in mock mode).` }; },
    async confirmPasswordReset(_phone, code) { await delay();
      if (code !== MOCK_OTP) throw new ApiError(400, `SAMPLE: use OTP ${MOCK_OTP}.`);
      return { message: "Password reset (sample). Please sign in again." }; },
    async me() { await delay(120); return { id: uuid(), phone_e164: "+233200000000", email: null, status: "ACTIVE",
      roles: ["admin"], permissions: ["riders.review", "merchants.review",
        "deliveries.ops",
        "deliveries.audit", "claims.review", "claims.pay",
        "money.reconcile", "money.payout", "money.refund"] }; },
    async createQuote(payload) {
      await delay();
      return makeQuote(payload);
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
    async getMerchant() { await delay(120);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      return merchant; },
    async applyAsMerchant(payload) { await delay(200);
      if (merchant) throw new ApiError(409, "A merchant application already exists for this account");
      merchant = { id: uuid(), owner_user_id: uuid(), legal_name: payload.legal_name,
        display_name: payload.display_name, business_type: payload.business_type,
        registration_number: payload.registration_number ?? null,
        tax_identification_number: null, contact_email: payload.contact_email ?? null,
        contact_phone_e164: payload.contact_phone, description: payload.description ?? null,
        status: "PENDING", rejection_reason: null, reviewed_at: null,
        created_at: new Date().toISOString(), updated_at: new Date().toISOString() };
      branches.push(mkBranch(payload.branch_name, payload.address_line_1, payload.area, payload.city));
      return merchant; },
    async updateMerchant(payload) { await delay(120);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      merchant = { ...merchant, ...payload,
        contact_phone_e164: payload.contact_phone ?? merchant.contact_phone_e164,
        updated_at: new Date().toISOString() };
      return merchant; },
    async listBranches() { await delay(120);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      return [...branches]; },
    async addBranch(payload) { await delay(150);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      const b = mkBranch(payload.name, payload.address_line_1, payload.area, payload.city);
      branches.push(b); return b; },
    async getMerchantSettlements() { await delay(150);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      /* SAMPLE: derived from delivered COD sample orders only. */
      const items = orders
        .filter((o) => o.status === "DELIVERED" && o.payment_method.startsWith("COD"))
        .map((o) => ({
          order_id: o.id, reference: o.reference,
          method: o.payment_method === "COD_MOMO" ? "MOMO" : "CASH",
          status: "RECORDED",
          expected_goods_pesewas: o.cod_amount_pesewas,
          expected_total_pesewas: o.total_collectable_pesewas,
          collected_goods_pesewas: o.cod_amount_pesewas,
          collected_total_pesewas: o.total_collectable_pesewas,
          remitted_pesewas: 0, outstanding_pesewas: o.cod_amount_pesewas,
          collected_at: o.created_at, remit_due_at: null,
        }));
      const sum = (k: keyof (typeof items)[number]) =>
        items.reduce((t, i) => t + (i[k] as number), 0);
      return { currency: "GHS", items, totals: { count: items.length,
        expected_goods_pesewas: sum("expected_goods_pesewas"),
        expected_total_pesewas: sum("expected_total_pesewas"),
        collected_goods_pesewas: sum("collected_goods_pesewas"),
        collected_total_pesewas: sum("collected_total_pesewas"),
        remitted_pesewas: sum("remitted_pesewas"),
        outstanding_pesewas: sum("outstanding_pesewas") } }; },
    async getMerchantInvoices() { await delay(150);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      const items = orders.map((o) => ({
        order_id: o.id, reference: o.reference, status: o.status,
        payment_method: o.payment_method, payment_state: o.payment_state,
        delivery_fee_pesewas: o.delivery_fee_pesewas,
        protection_fee_pesewas: o.protection_fee_pesewas,
        cod_fee_pesewas: o.cod_fee_pesewas,
        total_fees_pesewas: o.delivery_fee_pesewas + o.protection_fee_pesewas
          + o.cod_fee_pesewas,
        created_at: o.created_at,
      }));
      const sum = (k: "delivery_fee_pesewas" | "protection_fee_pesewas"
        | "cod_fee_pesewas" | "total_fees_pesewas") =>
        items.reduce((t, i) => t + i[k], 0);
      return { currency: "GHS", derived: true, items, totals: {
        count: items.length,
        delivery_fee_pesewas: sum("delivery_fee_pesewas"),
        protection_fee_pesewas: sum("protection_fee_pesewas"),
        cod_fee_pesewas: sum("cod_fee_pesewas"),
        total_fees_pesewas: sum("total_fees_pesewas") } }; },
    async createBulkQuotes(items) { await delay(250);
      if (!merchant) throw new ApiError(404, "Merchant application not found");
      if (merchant.status !== "APPROVED")
        throw new ApiError(403, "Bulk quotes are available to approved merchants only");
      if (items.length < 1 || items.length > 20)
        throw new ApiError(422, "Send between 1 and 20 quote lines");
      const results = items.map((payload, index) => {
        const digits = payload.recipient_phone.replace(/\D/g, "");
        if (digits.length < 9)
          return { index, ok: false, quote: null, error_code: "INVALID_PHONE",
            error_detail: "Enter a valid Ghana mobile number" };
        return { index, ok: true, quote: makeQuote(payload),
          error_code: null, error_detail: null };
      });
      const quoted = results.filter((r) => r.ok).length;
      return { items: results, quoted_count: quoted,
        failed_count: results.length - quoted }; },
    async reissueCodes(orderId) {
      await delay(200);
      const order = orders.find((o) => o.id === orderId) ?? orders[0];
      const count = (order?.codes_reissue_count ?? 0) + 1;
      if (order) order.codes_reissue_count = count;
      return {
        order_id: order?.id ?? orderId, reference: order?.reference ?? "YKP-SAMPLE",
        pickup_code: pin4(), delivery_pin: pin4(),
        codes_reissue_count: count, reissues_remaining: Math.max(0, 3 - count),
        pin_sms_enqueued: true,
      };
    },
    async cancelOrder(orderId) {
      await delay(200);
      const order = orders.find((o) => o.id === orderId) ?? orders[0];
      if (order) order.status = "CANCELLED_BY_SENDER";
      return { order_id: order?.id ?? orderId,
        reference: order?.reference ?? "YKP-SAMPLE",
        status: "CANCELLED_BY_SENDER", cancel_fee_pesewas: 0,
        cancel_fee_state: "NONE" };
    },
    async listMyClaims() { await delay(80); return []; },
    async fileClaim(orderId, payload) {
      await delay(200);
      return { id: uuid(), order_id: orderId, task_id: uuid(),
        claimant_user_id: uuid(), claim_type: payload.claim_type,
        status: "SUBMITTED", description: payload.description,
        claimed_amount_pesewas: payload.claimed_amount_pesewas,
        declared_value_pesewas: payload.claimed_amount_pesewas,
        covered_amount_pesewas: 0, approved_amount_pesewas: null,
        decision_reason: null, evidence_photo_keys: payload.evidence_photo_keys,
        proof_of_value_key: null, window_anchor_at: new Date().toISOString(),
        claim_deadline_at: new Date().toISOString(),
        submitted_at: new Date().toISOString(), reviewed_at: null,
        paid_at: null, payout_reference: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString() } as any;
    },
    async uploadClaimEvidence() { await delay(80); return "sample/claim-evidence"; },
    async listSavedAddresses() {
      await delay(60);
      return [...savedAddresses.values()]
        .sort((a, b) => b.created_at.localeCompare(a.created_at));
    },
    async createSavedAddress(payload) {
      await delay(80);
      const now = new Date().toISOString();
      const row: import("./types").CustomerAddress = {
        id: uuid(), user_id: "sample-user", label: payload.label,
        recipient_name: payload.recipient_name,
        recipient_phone_e164: payload.recipient_phone,
        address_line_1: payload.address_line_1,
        address_line_2: payload.address_line_2 ?? null,
        area: payload.area, city: payload.city, region: payload.region,
        country_code: payload.country_code ?? "GH",
        postal_code: payload.postal_code ?? null,
        latitude: payload.latitude, longitude: payload.longitude,
        place_id: payload.place_id ?? null,
        delivery_instructions: payload.delivery_instructions ?? null,
        is_default: savedAddresses.size === 0,
        created_at: now, updated_at: now,
      };
      savedAddresses.set(row.id, row);
      return { ...row };
    },
    async updateSavedAddress(addressId, payload) {
      await delay(80);
      const row = savedAddresses.get(addressId);
      if (!row) throw new ApiError(404, "Address not found");
      const next = { ...row, ...payload,
        recipient_phone_e164: payload.recipient_phone
          ?? row.recipient_phone_e164,
        updated_at: new Date().toISOString() };
      delete (next as Record<string, unknown>).recipient_phone;
      savedAddresses.set(addressId, next);
      return { ...next };
    },
    async deleteSavedAddress(addressId) {
      await delay(60);
      const row = savedAddresses.get(addressId);
      if (!row) throw new ApiError(404, "Address not found");
      savedAddresses.delete(addressId);
      return { ...row };
    },
    async getRating(taskId) { await delay(60); return ratings.get(taskId) ?? null; },
    async rateDelivery(taskId, stars, comment) {
      await delay(120);
      const order = orders.find((o) => o.delivery_task_id === taskId);
      if (!order || order.status !== "DELIVERED")
        throw new ApiError(422, "A delivery can be rated once it is delivered");
      const existing = ratings.get(taskId);
      const rating: import("./types").RatingResponse = {
        id: existing?.id ?? uuid(), task_id: taskId, order_id: order.id,
        rider_id: "sample-rider", stars,
        comment: comment?.trim() ? comment.trim() : null,
        created_at: existing?.created_at ?? new Date().toISOString(),
        rider_rating_average: stars, rider_rating_count: 1,
      };
      ratings.set(taskId, rating);
      return { ...rating };
    },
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
    async revealRiderContact(orderId) {
      await delay(120);
      const order = orders.find((o) => o.id === orderId);
      if (!order) throw new ApiError(404, "Order not found");
      // D7 in SAMPLE too: only while a rider is actively assigned.
      const active = ["ASSIGNED", "ARRIVING_PICKUP", "PICKED_UP", "EN_ROUTE",
        "ARRIVING_DROPOFF", "UNABLE_TO_DELIVER", "RETURNING"];
      if (!active.includes(order.status))
        throw new ApiError(409,
          "Your rider's number is available once a rider is assigned " +
          "and until the delivery ends.", "RIDER_CONTACT_NOT_AVAILABLE");
      return { order_id: order.id, task_id: order.delivery_task_id,
        rider_first_name: "Kwame", phone_e164: "+233200000099",
        revealed_at: new Date().toISOString() };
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
    async getCurrentJob() {
      await delay(80);
      if (!job) throw new ApiError(404, "No current job", "NO_CURRENT_JOB");
      return { ...job };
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
    async uploadProofPhoto(file) {
      await delay(80);
      return `sample/proof/${Date.now()}-${file.name.replace(/[^a-z0-9.]+/gi, "-")}`;
    },
    async uploadRiderDocument(file) {
      await delay(80);
      return `sample/rider-document/${Date.now()}-${file.name.replace(/[^a-z0-9.]+/gi, "-")}`;
    },

    /* F4 SAMPLE admin */
    async getBoard() { await delay(150);
      return { ...board, generatedAt: new Date().toISOString(),
        riders: board.riders.map((r) => ({ ...r })),
        tasks: board.tasks.map((t) => ({ ...t })),
        offers: board.offers.map((o) => ({ ...o })) }; },
    async getDispatchMonitor() { await delay(80); return {
      onlineRiders: 1, searchingTasks: 1, liveOffers: 0,
      diagnostics: [{ taskId: "sample-task", reference: "PD-SAMPLE",
        pickupArea: "Teshie",
        searchingStartedAt: new Date().toISOString(),
        riders: [{ riderId: "sample-rider", riderName: "Sample Rider",
          eligible: false, isReoffer: false, isOnline: true,
          reasons: ["Location stale (112s old, needs ≤60s)"],
          locationAgeSeconds: 112, locationAccuracyM: 2500,
          distanceToPickupM: 900 }] }] }; },
    async getPricingConfig() { await delay(80); return {
      pricing_version: "aggressive-v1", base_fare_pesewas: 1000,
      per_km_pesewas: 200, minimum_fare_pesewas: 1600,
      cancel_fee_en_route_pesewas: 800, wait_free_minutes: 5,
      wait_per_minute_pesewas: 40, wait_cap_pesewas: 800,
      rider_share_percent: 85, rider_minimum_pesewas: 1400,
      road_factor: 1.3, quote_ttl_seconds: 600, surge_enabled: false,
      surge_multiplier: 1, surge_max_multiplier: 1.25,
      dispatch_offer_expiry_seconds: 25,
      dispatch_ring_radii_m: [2000, 4000, 7000],
      dispatch_search_timeout_seconds: 600,
      dispatch_location_freshness_seconds: 60,
      liability_max_declared_pesewas: 50000,
      liability_included_cover_pesewas: 25000,
      liability_protection_rate_bps: 300,
      liability_protection_min_pesewas: 500,
      liability_protected_max_declared_pesewas: 200000,
      claim_window_business_days: 3, claims_reserve_per_order_pesewas: 50,
      cod_cash_max_per_order_pesewas: 50000,
      cod_rider_cash_cap_pesewas: 100000, cod_remit_deadline_time: "22:00",
      cod_remit_after_cap_hours: 4, cod_fee_pesewas: 200,
      cod_fee_rider_share_pesewas: 100,
      cod_momo_max_per_order_pesewas: 200000,
      cod_probation_deliveries: 20, cod_probation_days: 7,
      cod_probation_max_per_order_pesewas: 20000,
      cod_probation_cash_cap_pesewas: 50000 }; },
    async listAdminRiders(status) { await delay(100);
      return adminRiders.filter((r) => !status || r.status === status)
        .map((r) => ({ ...r })); },
    async reviewRider(id, action, reason) { await delay(120);
      const r = adminRiders.find((x) => x.id === id);
      if (!r) throw new ApiError(404, "Rider not found");
      if (action === "reject" && !reason?.trim())
        throw new ApiError(422, "Rejection reason is required");
      if (action === "suspend" && (reason?.trim().length ?? 0) < 3)
        throw new ApiError(422, "Suspension reason required (min 3 chars)", "OPS_ERROR");
      r.status = action === "approve" ? "APPROVED"
        : action === "reject" ? "REJECTED" : "SUSPENDED";
      r.rejection_reason = action === "approve" ? null : reason;
      r.reviewed_by = "sample-admin"; r.reviewed_at = new Date().toISOString();
      if (action === "suspend") r.suspension_effects = {
        cancelled_offer_task_id: null, cascaded_offer_rider_id: null,
        released_task_id: null, handover_required_task_id: null,
        set_offline: true };
      const br = board.riders.find((x) => x.riderId === id);
      if (br) { br.status = r.status; if (action === "suspend") br.isOnline = false; }
      auditPush(`RIDER_${action.toUpperCase()}`,
        `${r.first_name} ${r.last_name}`, reason ?? "—");
      return { ...r }; },
    async listAdminMerchants(status) { await delay(100);
      return adminMerchants.filter((m) => !status || m.status === status)
        .map((m) => ({ ...m })); },
    async reviewMerchant(id, action, reason) { await delay(120);
      const m = adminMerchants.find((x) => x.id === id);
      if (!m) throw new ApiError(404, "Merchant application not found");
      // Mirror backend transitions (admin.py _TRANSITIONS).
      const reviewable = ["PENDING", "UNDER_REVIEW"].includes(m.status);
      if (action === "approve" && !reviewable && m.status !== "SUSPENDED")
        throw new ApiError(409, `Cannot approve an application in status ${m.status}`);
      if (action === "reject" && !reviewable)
        throw new ApiError(409, `Cannot reject an application in status ${m.status}`);
      if (action === "reject" && !reason?.trim())
        throw new ApiError(422, "A rejection reason is required");
      if (action === "suspend" && m.status !== "APPROVED")
        throw new ApiError(409, `Cannot suspend an application in status ${m.status}`);
      m.status = action === "approve" ? "APPROVED"
        : action === "reject" ? "REJECTED" : "SUSPENDED";
      m.rejection_reason = action === "reject" ? reason : null;
      m.reviewed_by = "sample-admin"; m.reviewed_at = new Date().toISOString();
      m.updated_at = m.reviewed_at;
      auditPush(`MERCHANT_${action.toUpperCase()}`, m.display_name,
        reason ?? "—");
      return { ...m }; },
    async listAdminCustomers(q, limit) { await delay(100);
      const term = (q ?? "").trim().toLowerCase();
      return adminCustomers.filter((c) => !term
        || [c.phone_e164, c.email ?? "", c.first_name ?? "",
          c.last_name ?? ""].join(" ").toLowerCase().includes(term))
        .slice(0, limit ?? 50).map((c) => ({ ...c })); },
    async getAdminReport(): Promise<AdminReportSummary> { await delay(120);
      // SAMPLE aggregates, internally consistent; live mode sums real rows.
      const codGoods = collections.reduce(
        (s, c) => s + c.collected_goods_pesewas, 0);
      const codRemitted = collections.reduce(
        (s, c) => s + c.remitted_pesewas, 0);
      return { generated_at: new Date().toISOString(),
        orders_total: 42,
        orders_by_status: { DELIVERED: 31, EN_ROUTE: 2, SEARCHING: 1,
          CANCELLED: 5, RETURNED: 2, EXPIRED_NO_RIDER: 1 },
        orders_by_payment_state: { PAID: 14, COLLECTED: 17,
          COD_DUE_ON_DELIVERY: 3, AWAITING_PREPAYMENT: 1, REFUNDED: 7 },
        delivered_count: 31,
        delivery_fees_total_pesewas: 81400,
        delivery_fees_delivered_pesewas: 60420,
        cod_collected_goods_pesewas: codGoods,
        cod_collected_total_pesewas: collections.reduce(
          (s, c) => s + c.collected_total_pesewas, 0),
        cod_remitted_pesewas: codRemitted,
        cod_outstanding_pesewas: codGoods - codRemitted,
        merchants_by_status: Object.fromEntries(
          [...new Set(adminMerchants.map((m) => m.status))].map((s) =>
            [s, adminMerchants.filter((m) => m.status === s).length])),
        riders_by_status: Object.fromEntries(
          [...new Set(adminRiders.map((r) => r.status))].map((s) =>
            [s, adminRiders.filter((r) => r.status === s).length])),
        customers_count: 128,
        claims_by_status: { SUBMITTED: 1, PAID: 2 } }; },
    async listLockedCodes() { await delay(80); return locked.map((x) => ({ ...x })); },
    async unlockCode(orderId, codeType, reason) { await delay(100);
      const item = locked.find((x) => x.order_id === orderId);
      if (!item) throw new ApiError(409, "Code is not locked", "CODE_NOT_LOCKED");
      locked = locked.filter((x) => x.order_id !== orderId);
      auditPush("UNLOCK_CODE", item.reference, `${codeType}: ${reason}`);
      return { unlocked: true, reference: item.reference }; },
    async forceTransition(taskId, toStatus, reason, riderId) {
      await delay(120);
      const t = board.tasks.find((x) => x.taskId === taskId);
      if (!t) throw new ApiError(404, "Delivery task not found", "NOT_FOUND");
      if (toStatus === "ASSIGNED" && !riderId)
        throw new ApiError(422, "rider_id required for force-assign");
      t.status = toStatus; t.updatedAt = new Date().toISOString();
      if (riderId) { t.riderId = riderId;
        t.riderName = board.riders.find((r) => r.riderId === riderId)?.name ?? riderId; }
      if (toStatus === "SEARCHING") { t.riderId = null; t.riderName = null; }
      t.timeline.push({ status: toStatus, at: t.updatedAt,
        note: `Admin force: ${reason}` });
      auditPush("FORCE_TRANSITION", t.reference, `→ ${toStatus}: ${reason}`);
      return { task_id: t.taskId, order_id: t.orderId, reference: t.reference,
        status: t.status, assigned_rider_id: t.riderId, proof_type: null,
        version: 2, delivered_at: null, returned_at: null }; },
    async reassign(taskId, riderId, reason, custodyNote) {
      await delay(120);
      const t = board.tasks.find((x) => x.taskId === taskId);
      if (!t) throw new ApiError(404, "Delivery task not found", "NOT_FOUND");
      if (t.riderId === riderId)
        throw new ApiError(422, "Task is already assigned to this rider", "OPS_ERROR");
      t.riderId = riderId;
      t.riderName = board.riders.find((r) => r.riderId === riderId)?.name ?? riderId;
      t.updatedAt = new Date().toISOString();
      t.timeline.push({ status: t.status, at: t.updatedAt,
        note: `Reassigned to ${t.riderName}: ${reason}${custodyNote ? ` · custody: ${custodyNote}` : ""}` });
      auditPush("REASSIGN", t.reference, `→ ${t.riderName}: ${reason}`);
      return { task_id: t.taskId, order_id: t.orderId, reference: t.reference,
        status: t.status, assigned_rider_id: t.riderId, proof_type: null,
        version: 3, delivered_at: null, returned_at: null }; },
    async listWithoutPin(include) { await delay(80);
      return withoutPin.filter((x) => include || !x.disposition)
        .map((x) => ({ ...x })); },
    async dispositionWithoutPin(taskId, disposition, note) {
      await delay(100);
      const item = withoutPin.find((x) => x.task_id === taskId);
      if (!item) throw new ApiError(404, "Without-PIN item not found");
      if (item.disposition) throw new ApiError(409, "Already dispositioned");
      item.disposition = disposition; item.disposition_note = note;
      item.dispositioned_at = new Date().toISOString();
      auditPush("WITHOUT_PIN_DISPOSITION", item.reference ?? taskId,
        `${disposition}: ${note}`);
      return { ...item }; },
    async listContactReveals() { await delay(80);
      return reveals.map((x) => ({ ...x })); },
    async listClaims(status) { await delay(100);
      return claims.filter((c) => !status || c.status === status)
        .map((c) => ({ ...c })); },
    async claimAction(id, action, body) { await delay(120);
      const c = claims.find((x) => x.id === id);
      if (!c) throw new ApiError(404, "Claim not found");
      if (action === "start-review" && c.status === "SUBMITTED")
        c.status = "UNDER_REVIEW";
      if (action === "approve" && ["SUBMITTED", "UNDER_REVIEW"].includes(c.status)) {
        const goods = (body.approved_goods_pesewas as number | null)
          ?? Math.min(c.claimed_amount_pesewas, c.cover_cap_pesewas);
        const fee = (body.approved_fee_refund_pesewas as number | null)
          ?? c.delivery_fee_pesewas;
        c.approved_goods_pesewas = goods; c.approved_fee_refund_pesewas = fee;
        c.approved_total_pesewas = goods + fee;
        c.reserve_draw_pesewas = Math.min(goods + fee, 18000);
        c.platform_shortfall_pesewas = goods + fee - c.reserve_draw_pesewas;
        c.status = "APPROVED"; c.approved_at = new Date().toISOString();
      }
      if (action === "reject") { c.status = "REJECTED";
        c.rejection_reason = String(body.reason ?? "");
        c.rejected_at = new Date().toISOString(); }
      if (action === "pay" && c.status === "APPROVED") {
        c.status = "PAID"; c.paid_at = new Date().toISOString();
        c.payout_method = String(body.payout_method ?? "MOMO");
        c.payout_reference = String(body.payout_reference ?? ""); }
      c.updated_at = new Date().toISOString();
      auditPush(`CLAIM_${action.toUpperCase()}`, c.id,
        `status ${c.status}`);
      return { ...c }; },
    async getReconciliation() { await delay(120);
      const overdue = collections.filter((c) => c.outstanding_pesewas > 0
        && c.remit_due_at && Date.parse(c.remit_due_at) < Date.now());
      return { ledger_total_debit_pesewas: 1254000,
        ledger_total_credit_pesewas: 1254000, ledger_balanced: true,
        account_balances: { escrow: -84200, rider_earnings_payable: -38600,
          sender_cod_payable: -51200, claims_reserve: -18000 },
        provider_clearing_pesewas: 23100, escrow_held_pesewas: 84200,
        sender_cod_payable_pesewas: 51200,
        rider_earnings_owed_pesewas: 38600,
        rider_cash_outstanding_pesewas: collections.reduce(
          (s, c) => s + c.outstanding_pesewas, 0),
        customer_receivables_pesewas: 0, claims_reserve_pesewas: 18000,
        open_cod_collections: collections.map((c) => ({ ...c })),
        overdue_cod_collections: overdue.map((c) => ({ ...c })),
        payment_intents_by_status: { CAPTURED: 41, PENDING: 2, FAILED: 1 } }; },
    async listCodCollections() { await delay(80);
      return collections.map((c) => ({ ...c })); },
    async createPayoutBatch(riderIds) { await delay(200);
      const items = (riderIds?.length ? riderIds : ["rider-kwame", "rider-yaw"])
        .map((rider_id) => ({ rider_id, gross_pesewas: 19300,
          cash_offset_pesewas: 0, net_pesewas: 19300, status: "PAID" }));
      auditPush("PAYOUT_BATCH", "SAMPLE batch",
        `${items.length} riders (fake provider in backend)`);
      return { id: uuid(), status: "PAID", provider: "FAKE",
        provider_reference: `SAMPLE-${Date.now()}`,
        total_gross_pesewas: 19300 * items.length,
        total_cash_offset_pesewas: 0,
        total_net_pesewas: 19300 * items.length, items,
        paid_at: new Date().toISOString(),
        created_at: new Date().toISOString() }; },
    async createRefund(orderId, amountPesewas, reason) { await delay(150);
      auditPush("REFUND", orderId, `${amountPesewas} pesewas: ${reason}`);
      return { id: uuid(), order_id: orderId,
        amount_pesewas: amountPesewas, reason, status: "PROCESSED",
        provider_reference: `SAMPLE-${Date.now()}`,
        created_at: new Date().toISOString() }; },
    async listAudit() { await delay(80); return audit.map((x) => ({ ...x })); },
    /* F5 Bachs SAMPLE — no network, no real checkout, no money. */
    /* Web Push SAMPLE: honestly not configured, never subscribes. */
    async getPushConfig() { await delay(20);
      return { enabled: false, public_key: null, fcm_enabled: false }; },
    async savePushSubscription() {
      throw new Error("Push notifications are not available in SAMPLE mode."); },
    async deletePushSubscription() { await delay(20);
      return { subscribed: false, removed: false }; },
    async saveDeviceToken() {
      throw new Error("Native push is not available in SAMPLE mode."); },
    async deleteDeviceToken() { await delay(20);
      return { registered: false, removed: false }; },
    async getPaymentConfig() { await delay(40);
      return { provider: "bachs", bachs_enabled: true,
        momo_available: true, cod_cash_available: true, bachs_fee_bps: 350 }; },
    async createPrepaidIntent(orderId) { await delay(120);
      return { id: uuid(), order_id: orderId,
        purpose: "PREPAID_DELIVERY_FEE", amount_pesewas: 1600,
        currency: "GHS", provider: "bachs",
        provider_reference: `YP-SAMPLE-${Date.now()}`,
        status: "REQUIRES_PAYMENT",
        instructions: "SAMPLE checkout — no real payment in mock mode.",
        checkout_url: "https://checkout.invalid/sample",
        checkout_id: "chk_sample", estimated_fee_pesewas: 56,
        actual_fee_pesewas: null, expires_at: null, captured_at: null,
        created_at: new Date().toISOString() }; },
    async codMomoCheckout(taskId) { await delay(120);
      const amount = 51600, fee = Math.floor(amount * 0.035 + 0.5);
      const collection = collections[0] ?? {
        id: uuid(), order_id: "sample-order", task_id: taskId,
        rider_id: "rider-kwame", method: "MOMO", status: "PENDING_PROVIDER",
        expected_goods_pesewas: 50000, expected_fee_pesewas: 1600,
        expected_cod_fee_pesewas: 0, expected_total_pesewas: amount,
        collected_total_pesewas: amount, collected_goods_pesewas: 0,
        remitted_pesewas: 0, outstanding_pesewas: 0,
        reference: "YP-SAMPLE-COD", collected_at: new Date().toISOString(),
        remit_due_at: null };
      return { collection: { ...collection },
        intent: null, checkout_url: "https://checkout.invalid/sample-cod",
        amount_pesewas: amount, goods_pesewas: 50000,
        estimated_bachs_fee_pesewas: fee,
        sender_payable_after_fee_pesewas: 50000 - fee, settled: false }; },
    async listPaymentIntents() { await delay(60); return []; },
    async listWebhookEvents() { await delay(60); return []; },
    async reconcilePayments() { await delay(80);
      return { checked: 0, captured: 0, closed: 0, pending_seen: 0,
        stopped: null }; },
    async reverifyPayment() { await delay(80);
      return { status: "REQUIRES_PAYMENT", captured: false }; },
    async markPaymentPaid(intentId) { await delay(80);
      return { id: intentId, order_id: "sample-order",
        purpose: "PREPAID_DELIVERY_FEE", amount_pesewas: 1600,
        currency: "GHS", provider: "bachs",
        provider_reference: "YP-SAMPLE", status: "CAPTURED",
        instructions: null, checkout_url: null, checkout_id: null,
        estimated_fee_pesewas: 56, actual_fee_pesewas: 56,
        expires_at: null, captured_at: new Date().toISOString(),
        created_at: new Date().toISOString() }; },
  };
}
