import { describe, expect, it } from "vitest";
import { createMockApi, MOCK_DELIVERY_PIN, MOCK_PICKUP_CODE } from "../api/mock";
import {
  codCapLevel, codCapPercent, googleMapsDirectionsUrl, jobStepIndex,
  locationIsStale, nextRiderAction, offerExpired, offerSecondsLeft,
  osmDirectionsUrl, parseCodeAttempt, summariseEarnings,
  validateUnableToDeliver, validateWithoutPin,
} from "../lib/rider";

describe("rider job-flow rules (backend slice 4/5/7 mirrors)", () => {
  it("maps statuses to steps and next actions", () => {
    expect(jobStepIndex("ASSIGNED")).toBe(0);
    expect(jobStepIndex("ARRIVING_DROPOFF")).toBe(4);
    expect(jobStepIndex("RETURNING")).toBe(-1);
    expect(nextRiderAction("ASSIGNED")).toBe("arrive-pickup");
    expect(nextRiderAction("ARRIVING_PICKUP")).toBe("confirm-pickup");
    expect(nextRiderAction("PICKED_UP")).toBe("depart");
    expect(nextRiderAction("EN_ROUTE")).toBe("arrive-dropoff");
    expect(nextRiderAction("ARRIVING_DROPOFF")).toBe("complete");
    expect(nextRiderAction("UNABLE_TO_DELIVER")).toBe("wait-return-instruction");
    expect(nextRiderAction("RETURNING")).toBe("return-complete");
    expect(nextRiderAction("DELIVERED")).toBe("none");
  });
  it("builds Google Maps + OSM navigation deep links", () => {
    const dest = { latitude: 5.564, longitude: -0.143 };
    expect(googleMapsDirectionsUrl(dest)).toContain("google.com/maps/dir");
    expect(googleMapsDirectionsUrl(dest)).toContain("5.564,-0.143");
    expect(osmDirectionsUrl(dest)).toContain("openstreetmap.org/directions");
  });
  it("offer countdown expires at 25s (auto-decline point)", () => {
    const exp = new Date(100_000).toISOString();
    expect(offerSecondsLeft(exp, 75_000)).toBe(25);
    expect(offerExpired(exp, 99_999)).toBe(false);
    expect(offerExpired(exp, 100_000)).toBe(true);
  });
  it("location stale after 60s (dispatch eligibility)", () => {
    expect(locationIsStale(null, 1000)).toBe(true);
    expect(locationIsStale(0, 60_000)).toBe(false);
    expect(locationIsStale(0, 61_000)).toBe(true);
  });
  it("parses code attempts and lockout from backend errors", () => {
    expect(parseCodeAttempt("CODE_MISMATCH",
      "Code does not match (attempt 2 of 5)"))
      .toEqual({ attemptsUsed: 2, attemptsLeft: 3, locked: false });
    expect(parseCodeAttempt("CODE_LOCKED",
      "Too many wrong attempts; contact support to unlock").locked).toBe(true);
    expect(parseCodeAttempt(null, "other").attemptsLeft).toBeNull();
  });
  it("without-PIN needs photo + reason (D10 flagged)", () => {
    expect(validateWithoutPin({ reason: "", proofPhotoKey: "k" })).toMatch(/reason/);
    expect(validateWithoutPin({ reason: "phone dead", proofPhotoKey: null }))
      .toMatch(/photo/);
    expect(validateWithoutPin({ reason: "phone dead", proofPhotoKey: "k" }))
      .toBeNull();
  });
  it("unable-to-deliver needs wait + contact attempt", () => {
    expect(validateUnableToDeliver(
      { reason: "no answer", contactAttempts: 0, waitedSeconds: 600 }))
      .toMatch(/contact/);
    expect(validateUnableToDeliver(
      { reason: "no answer", contactAttempts: 2, waitedSeconds: 60 }))
      .toMatch(/Wait/);
    expect(validateUnableToDeliver(
      { reason: "no answer", contactAttempts: 2, waitedSeconds: 300 }))
      .toBeNull();
  });
  it("COD cap levels: ok / near / at-cap / overdue", () => {
    expect(codCapLevel(10000, 100000)).toBe("ok");
    expect(codCapLevel(85000, 100000)).toBe("near");
    expect(codCapLevel(100000, 100000)).toBe("at-cap");
    expect(codCapLevel(10000, 100000, 500)).toBe("overdue");
    expect(codCapPercent(150000, 100000)).toBe(100);
  });
  it("summarises today/week earnings", () => {
    const now = new Date("2026-12-24T12:00:00"); // Thursday
    const s = summariseEarnings([
      { taskId: "1", reference: "A", completedAt: "2026-12-24T09:00:00",
        earningsPesewas: 1600, codCollectedPesewas: 0 },
      { taskId: "2", reference: "B", completedAt: "2026-12-22T09:00:00",
        earningsPesewas: 1400, codCollectedPesewas: 0 },
      { taskId: "3", reference: "C", completedAt: "2026-12-10T09:00:00",
        earningsPesewas: 2000, codCollectedPesewas: 0 },
    ], now);
    expect(s.todayPesewas).toBe(1600);
    expect(s.weekPesewas).toBe(3000);
    expect(s.weekJobs).toBe(2);
  });
});

async function acceptedJob() {
  const api = createMockApi();
  await api.setAvailability(true);
  const [offer] = await api.listOffers();
  const accepted = await api.respondToOffer(offer.id, true);
  return { api, taskId: accepted.task_id };
}

describe("mock rider job simulation (SAMPLE)", () => {
  it("full job: offer -> pickup code -> PIN + exact COD -> delivered", async () => {
    const { api, taskId } = await acceptedJob();
    let job = await api.getJob(taskId);
    expect(job.status).toBe("ASSIGNED");
    expect(job.sender.phone_e164).toBeTruthy(); // revealed after assignment
    expect(job.total_collectable_pesewas).toBe(17120);
    job = await api.arrivePickup(taskId);
    expect(job.status).toBe("ARRIVING_PICKUP");
    await expect(api.confirmPickup(taskId, "0000"))
      .rejects.toThrow(/attempt 1 of 5/);
    job = await api.confirmPickup(taskId, MOCK_PICKUP_CODE);
    expect(job.status).toBe("PICKED_UP");
    job = await api.depart(taskId);
    expect(job.status).toBe("EN_ROUTE");
    job = await api.arriveDropoff(taskId);
    expect(job.status).toBe("ARRIVING_DROPOFF");
    const before = await api.getEarnings();
    job = await api.completeDelivery(taskId, {
      pin: MOCK_DELIVERY_PIN, without_pin_reason: null, proof_photo_key: null,
      cod_collected_pesewas: 17120, cod_collection_method: "CASH",
      cod_reference: null,
    });
    expect(job.status).toBe("DELIVERED");
    expect(job.proof_type).toBe("PIN");
    const after = await api.getEarnings();
    expect(after.cod_cash_outstanding_pesewas)
      .toBe(before.cod_cash_outstanding_pesewas + 15000);
    expect(after.completed_deliveries).toBe(before.completed_deliveries + 1);
    const remit = await api.recordRemittance(
      after.cod_cash_outstanding_pesewas, "MOMO", "SAMPLE-REF");
    expect(remit.outstanding_after_pesewas).toBe(0);
  });
  it("rejects wrong COD amount and missing COD record", async () => {
    const { api, taskId } = await acceptedJob();
    await api.arrivePickup(taskId);
    await api.confirmPickup(taskId, MOCK_PICKUP_CODE);
    await api.depart(taskId);
    await api.arriveDropoff(taskId);
    await expect(api.completeDelivery(taskId, {
      pin: MOCK_DELIVERY_PIN, without_pin_reason: null, proof_photo_key: null,
      cod_collected_pesewas: null, cod_collection_method: null,
      cod_reference: null,
    })).rejects.toThrow(/COD collection/);
    await expect(api.completeDelivery(taskId, {
      pin: MOCK_DELIVERY_PIN, without_pin_reason: null, proof_photo_key: null,
      cod_collected_pesewas: 15000, cod_collection_method: "CASH",
      cod_reference: null,
    })).rejects.toThrow(/exactly/);
  });
  it("without-PIN requires photo+reason and is flagged", async () => {
    const { api, taskId } = await acceptedJob();
    await api.arrivePickup(taskId);
    await api.confirmPickup(taskId, MOCK_PICKUP_CODE);
    await api.depart(taskId);
    await api.arriveDropoff(taskId);
    await expect(api.completeDelivery(taskId, {
      pin: null, without_pin_reason: "phone dead", proof_photo_key: null,
      cod_collected_pesewas: 17120, cod_collection_method: "CASH",
      cod_reference: null,
    })).rejects.toThrow(/reason and a proof photo/);
    const key = await api.uploadProofPhoto(new File(["x"], "door.jpg", { type: "image/jpeg" }));
    const job = await api.completeDelivery(taskId, {
      pin: null, without_pin_reason: "phone dead, ID checked",
      proof_photo_key: key, cod_collected_pesewas: 17120,
      cod_collection_method: "CASH", cod_reference: null,
    });
    expect(job.proof_type).toBe("WITHOUT_PIN");
  });
  it("PIN locks after 5 wrong attempts", async () => {
    const { api, taskId } = await acceptedJob();
    await api.arrivePickup(taskId);
    await api.confirmPickup(taskId, MOCK_PICKUP_CODE);
    await api.depart(taskId);
    await api.arriveDropoff(taskId);
    for (let i = 1; i <= 5; i++) {
      await expect(api.completeDelivery(taskId, {
        pin: "9999", without_pin_reason: null, proof_photo_key: null,
        cod_collected_pesewas: 17120, cod_collection_method: "CASH",
        cod_reference: null,
      })).rejects.toThrow(new RegExp(`attempt ${i} of 5`));
    }
    await expect(api.completeDelivery(taskId, {
      pin: MOCK_DELIVERY_PIN, without_pin_reason: null, proof_photo_key: null,
      cod_collected_pesewas: 17120, cod_collection_method: "CASH",
      cod_reference: null,
    })).rejects.toThrow(/Too many wrong attempts/);
  });
  it("unable-to-deliver -> returning -> return code", async () => {
    const { api, taskId } = await acceptedJob();
    await api.arrivePickup(taskId);
    await api.confirmPickup(taskId, MOCK_PICKUP_CODE);
    await api.depart(taskId);
    await api.arriveDropoff(taskId);
    let job = await api.unableToDeliver(taskId, "Recipient not answering", 3);
    expect(job.status).toBe("UNABLE_TO_DELIVER");
    job = await api.getJob(taskId); // SAMPLE sender instructs return
    expect(job.status).toBe("RETURNING");
    job = await api.returnComplete(taskId, MOCK_PICKUP_CODE);
    expect(job.status).toBe("RETURNED");
    expect(job.proof_type).toBe("RETURN_CODE");
  });
  it("decline cascades to a second sample offer; profile/vehicle/docs load", async () => {
    const api = createMockApi();
    const profile = await api.getRiderProfile();
    expect(profile.status).toBe("APPROVED");
    expect(await api.listVehicles()).toHaveLength(1);
    expect((await api.listDocuments())[0].document_type).toBe("GOVERNMENT_ID");
    await api.setAvailability(true);
    const [first] = await api.listOffers();
    await api.respondToOffer(first.id, false);
    const [second] = await api.listOffers();
    expect(second).toBeTruthy();
    expect(second.id).not.toBe(first.id);
    const loc = await api.postLocation(5.556, -0.182, 18);
    expect(loc.last_location_at).toBeTruthy();
    expect((await api.getEarningsHistory()).length).toBeGreaterThan(0);
  });
  it("document upload returns a key then submits for review (mock)", async () => {
    const api = createMockApi();
    const file = new File(["x"], "ghana-card.pdf", { type: "application/pdf" });
    const key = await api.uploadRiderDocument(file);
    expect(key).toContain("sample/rider-document/");
    const doc = await api.submitDocument({
      document_type: "GOVERNMENT_ID", storage_key: key,
      original_filename: file.name, mime_type: file.type, expires_on: null });
    expect(doc.status).toBe("PENDING");
    expect(doc.mime_type).toBe("application/pdf");
    expect((await api.listDocuments())[0].id).toBe(doc.id);
  });
});
