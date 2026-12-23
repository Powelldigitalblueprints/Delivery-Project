# Uber and Uber Eats workflow benchmark for Project Delivery

**Status:** Preliminary desk-research baseline  
**Prepared:** 20 December 2026  
**Reference products:** Uber Courier / Uber Driver and Uber Eats  
**Purpose:** Identify workflow patterns that can inform Project Delivery without copying proprietary code, branding, artwork or protected interface assets.

## 1. Scope and evidence standard

This document records patterns described in publicly available official Uber documentation. It is not a report of a completed REA inspection of the installed Uber or Uber Eats mobile applications. No Uber application package, private account, device session, source code or runtime/network capture was supplied or inspected for this study.

Evidence labels used below:

- **Documented:** directly described by an official public Uber source linked in this document.
- **Design implication:** a recommendation for Project Delivery based on the documented behaviour and our existing product decisions.
- **To validate with REA:** an interaction or technical detail that requires lawful, direct observation in an authorized test environment before it should be treated as fact.

Use REA only for software and systems that the operator owns or is authorized to examine. Do not bypass authentication, payment controls, access restrictions or platform protections. Do not collect another person's personal data or credentials.

## 2. Reference workflow A: Uber Courier

### Documented customer journey

Uber describes Courier as a package pickup and drop-off request made through the Uber app. Its public page highlights live tracking, trip sharing and PIN delivery verification. It also describes restrictions on prohibited items, package value, weight and vehicle fit.

Reference: https://www.uber.com/gh/en/item-delivery/

### Project Delivery implications

1. Keep pickup and destination entry early in the booking journey.
2. Collect parcel details before pricing: category, size or weight band, description, handling instructions and optional photograph.
3. Validate prohibited-item and vehicle-capacity rules before accepting payment.
4. Present a server-calculated quote with a clear expiry time.
5. Show booking confirmation and dispatch progress as separate states.
6. Provide live tracking once a rider has accepted and started the delivery.
7. Use a delivery PIN or another auditable proof method at handover. GPS proximity alone must not complete a delivery.
8. Support customer-to-recipient coordination without exposing private phone numbers unnecessarily.

### To validate with REA

- Exact screen order and field labels in the current app version.
- Whether the parcel category changes required questions or vehicle choices.
- Quote refresh and expiry behaviour.
- Cancellation choices and fee disclosure.
- PIN entry, failed verification and exception handling.
- What the customer sees when a rider is reassigned or loses connectivity.

## 3. Reference workflow B: Uber Driver delivery flow

Uber's public driver guidance describes going online, receiving nearby delivery requests, accepting a request, confirming the correct order with the merchant using the name and order number, and contacting the customer if the address cannot be found.

Reference: https://www.uber.com/gb/en/deliver/basics/making-deliveries/how-to-deliver/

### Project Delivery implications

1. Rider availability must be explicit. Going online should not silently imply acceptance of a job.
2. A job offer should show enough information to make an informed decision: pickup area, destination area, estimated distance and time, delivery type, estimated earnings and offer expiry.
3. At collection, require a reference check against the merchant or sender record.
4. Make pickup confirmation a deliberate rider action.
5. Provide navigation handoff, customer contact and delivery instructions in the active job view.
6. Keep delivery completion separate from arrival at the destination. Require PIN, recipient confirmation or an approved exception workflow.
7. Record rejected, expired and accepted offers for dispatch analysis.

### To validate with REA

- Offer countdown and timeout behaviour.
- What information is visible before acceptance versus after acceptance.
- The sequence for arriving, waiting, collecting and starting a trip.
- Offline and GPS-permission recovery states.
- Customer-unreachable and unsafe-drop-off handling.
- How earnings are explained before and after a job.

## 4. Reference workflow C: Uber Eats merchant and fulfilment operations

Uber's merchant documentation describes order acceptance and management, delivery-person assignment, live courier tracking, order status notifications, store hours and item availability controls. Its order-management guide also describes delaying or cancelling orders and seeing courier arrival information.

References:
- https://help.uber.com/merchants-and-restaurants/article/live-order-tracking---faq?nodeId=d006582e-113f-4423-9d33-e938de34b3a2
- https://merchants.ubereats.com/cz/en/resources/articles/what-is-last-mile-delivery-tracking/
- https://tb-static.uber.com/prod/udam-assets/c08bf9fb-f23e-53d4-b98d-fbe5b1c281a4.pdf

### Documented fulfilment and tracking patterns

- Merchant orders move through preparation and delivery stages.
- Customers can receive a notification when the courier is on the way.
- Courier location can be shared with customers during delivery.
- Merchant tools support order management, delivery-person visibility, store hours and item availability.
- Uber documents optional QR-based handoff for some merchant-owned courier workflows. Scanning associates the courier with an order and enables customer tracking and communication.
- Uber's separate Delivery Manager documentation describes assigning orders to online couriers and using explicit Start delivery and Complete delivery actions to activate tracking and close the job.

### Project Delivery implications

1. Merchant order acceptance should have a response deadline and a clear reject path.
2. Preparation status should be separate from rider dispatch status.
3. Merchants need item availability controls that can be changed while the store is operating.
4. The merchant should be able to mark an order ready for pickup.
5. Rider collection should be verified against an order reference or QR code.
6. Customer tracking should begin at the appropriate delivery-start event, not merely when a rider is assigned.
7. Merchant, rider and customer views should use a shared, consistent delivery-task status history.
8. Support late preparation, merchant rejection, unavailable items, rider waiting time and customer cancellation rules.

### Intentional difference from Uber

Some Uber merchant-courier workflows support batching. Project Delivery's confirmed launch rule is one active delivery per rider and no delivery batching. We should preserve that simpler launch policy unless operating data later justifies a controlled change.

## 5. Reference workflow D: merchant-owned courier tracking

Uber's Live Order Tracking FAQ describes an optional QR code flow. A merchant's own courier scans an order QR code, sees delivery details in the Driver app, can navigate using a preferred maps app, can communicate with the customer, and marks the delivery complete. Customer location sharing begins after the scan. The FAQ also notes that the latest device to scan is the one tracked if multiple couriers scan the same order.

Reference: https://help.uber.com/merchants-and-restaurants/article/live-order-tracking---faq?nodeId=d006582e-113f-4423-9d33-e938de34b3a2

### Project Delivery implications

A QR or short-code handoff can reduce wrong-order collection. For launch, use it as a pickup verification mechanism tied to the delivery task, not as a way to let several riders compete to publish location. The accepted assignment must remain authoritative. Reassignment must revoke the prior rider's tracking authority and create an audited handover event.

## 6. Consolidated product recommendations

| Area | Recommendation for Project Delivery | Priority |
|---|---|---|
| Courier booking | Structured parcel details, prohibited-item checks, server quote and expiry | P0 |
| Rider offers | Clear earnings, distance, time, pickup area, destination area and expiry | P0 |
| Pickup verification | Order reference or QR confirmation before custody changes | P0 |
| Delivery proof | PIN or recipient confirmation, with audited exception flow | P0 |
| Merchant operations | Accept, reject, prepare, ready, pause orders and update item availability | P0 |
| Customer tracking | Status timeline, rider identity, map, ETA and privacy-safe contact | P0 |
| Dispatch | Online availability, offer timeout, assignment lock and audited reassignment | P0 |
| Exceptions | Merchant delay, customer unreachable, wrong item, breakdown, cancellation and failed handover | P0 |
| QR handoff | Add QR/short code to pickup verification after basic reference flow works | P1 |
| Advanced dispatch | Consider batching only after launch data and explicit product decision | Later |

## 7. Fit with the existing Project Delivery architecture

The following confirmed decisions remain unchanged:

- Courier orders and marketplace orders remain separate business records.
- Both create a shared `delivery_task` for dispatch, tracking and proof.
- One merchant per marketplace cart and checkout.
- One active delivery per rider, with no batching at launch.
- Cash on delivery is supported for courier and marketplace orders, with separate collection and remittance records.
- Flutter customer and rider apps, React merchant/admin portals, FastAPI backend, PostgreSQL/PostGIS, Redis workers, WebSockets, Paystack and Google Maps.
- Financial records use an immutable double-entry ledger.

The benchmark supports keeping a unified delivery-task lifecycle while preserving distinct courier and marketplace order lifecycles.

## 8. Suggested state model to validate

### Marketplace order

`PLACED -> ACCEPTED -> PREPARING -> READY_FOR_PICKUP -> PICKED_UP -> DELIVERED`

Additional terminal or exception states should include `REJECTED`, `CANCELLED`, `REFUND_PENDING` and `REFUNDED`, with transitions controlled by role and payment state.

### Delivery task

`PENDING_DISPATCH -> OFFERING -> ASSIGNED -> ARRIVED_AT_PICKUP -> PICKED_UP -> IN_TRANSIT -> ARRIVED_AT_DROPOFF -> DELIVERED`

Exception states should be modelled explicitly, not hidden inside free-text notes. Examples include `NO_RIDER_AVAILABLE`, `CUSTOMER_UNREACHABLE`, `MERCHANT_DELAY`, `DELIVERY_FAILED`, `CANCELLED` and `REQUIRES_SUPPORT`.

The exact enums and transitions must be settled before implementation. The sequence above is a review proposal, not an approved migration.

## 9. REA-assisted validation plan

The REA project README describes a local CLI and MCP setup. It instructs users to install from the trusted project or npm package, run setup from a trusted folder outside the project being analysed, review the setup plan, approve it, and restart the agent. The README currently lists Node.js `^22.23.4 || ^24.22.1 || >=26.12.1` for the package.

Project: https://github.com/morluto/rea  
Setup guide: https://rea.tools/get-started/  
First investigation: https://rea.tools/first-investigation/

Suggested controlled investigation:

1. Install REA locally from the official project or npm package after reviewing its setup plan.
2. Use an authorized test device and test accounts. Do not provide passwords, OTPs, payment credentials or personal customer records to the analysis.
3. Record app name, platform, app version, locale, date and test scenario.
4. Inspect only accessible UI behaviour and authorized runtime evidence.
5. For each observed interaction, record the initiating action, visible state change, network or local evidence where lawfully available, error states and uncertainty.
6. Save screenshots and logs only when permitted and redact personal or payment information.
7. Compare observed behaviour with this benchmark. Update Project Delivery requirements only when evidence is clear and the change is approved.
8. Do not copy Uber source code, proprietary assets, exact branded UI or confidential data.

### Test scenarios

- Customer books a parcel with a valid and invalid package category.
- Customer edits pickup or destination before payment.
- Rider receives, accepts, rejects and times out an offer.
- Rider arrives, verifies pickup and starts delivery.
- Customer tracks rider, contacts rider and completes PIN handoff.
- Merchant accepts, delays, rejects and marks an order ready.
- Merchant changes item availability during an active store session.
- Rider cannot reach customer or merchant.
- Rider loses connectivity during an active delivery.
- Admin reassigns a task and the previous rider's tracking access is revoked.

## 10. Open questions before changing implementation

1. Should pickup verification support both QR scan and manually entered short code at launch, or begin with short code only?
2. Should rider-to-customer communication use masked calling, in-app chat, or both?
3. Which delivery proof fallback should be allowed when a recipient cannot provide a PIN?
4. Which merchant delay and cancellation rules should apply to paid and COD orders?
5. Which of these workflows should be measured as launch service-level indicators?

## 11. Source register

1. Uber Courier: https://www.uber.com/gh/en/item-delivery/
2. Uber Driver delivery guidance: https://www.uber.com/gb/en/deliver/basics/making-deliveries/how-to-deliver/
3. Uber Eats Live Order Tracking FAQ: https://help.uber.com/merchants-and-restaurants/article/live-order-tracking---faq?nodeId=d006582e-113f-4423-9d33-e938de34b3a2
4. Uber Eats last-mile delivery tracking: https://merchants.ubereats.com/cz/en/resources/articles/what-is-last-mile-delivery-tracking/
5. Uber Eats Orders training guide: https://tb-static.uber.com/prod/udam-assets/c08bf9fb-f23e-53d4-b98d-fbe5b1c281a4.pdf
6. Uber Eats merchant-owned courier Delivery Manager: https://help.uber.com/en-AU/merchants-and-restaurants/article/verwalten-von-lieferungen-mit-eigenen-kurierinnen-nutzen-sie-ihren-eigenen-kurierin-byoc%C2%A0%E2%80%93-delivery-manager?nodeId=5c0c5495-d3d4-487f-9791-bbf3e9b9152c
7. REA repository and setup: https://github.com/morluto/rea

---

## Batches 4–6 desk research (policy-stated, not observed) — 23 Dec 2026

Added 23 December 2026. Abdul's decision: desk research only for now, no live order.
Everything in this section is **policy-stated** (Uber Help/terms/developer docs and Ghana
market sources), **not observed** in the Accra app. Batches 1–3 of the REA inspection
(booking/location, pricing/payment, review/package conditions/prohibited items) remain the
only observed evidence. Most Uber help pages are not Ghana-specific; Ghana figures are
flagged and need in-app confirmation.

### Batch 4 — assignment / dispatch (policy-stated)

- Courier request behaves like a ride request: a nearby driver/rider gets an offer card and
  may accept or decline. Drivers may cancel for any reason — package too heavy/large,
  poorly packaged, prohibited item.
- Pickup/dropoff addresses cannot be changed after the request is confirmed.
- Sender/receiver name + phone must be entered up front; this is what enables the delivery PIN.
- Ghana (third-party source, verify in app): package value under GH₵280, under 15 kg, fits
  car trunk or bike topbox; banned: letters, alcohol, medication, dangerous/illegal items.
- Fare = base + time + distance, surge may apply (driver-side page). No published Ghana
  rate card found.

### Batch 5 — tracking / communication (policy-stated)

- Both sender and recipient can track in-app; sender is advised to share the trip so the
  recipient can follow live.
- In-app call/message to the driver while the delivery is active.
- Recipient is expected to meet the rider at the curb/door; leave-at-door only on the
  sender's written in-app instruction — never on a verbal ask alone.
- If the recipient is not there within ~5 minutes of arrival, the rider contacts the sender
  to coordinate drop-off or return; return trip fare is added to the total.
- PIN problems: rider uses in-app help to reach the sender; if the recipient is present but
  cannot give the PIN, "Deliver without PIN" exists as a fallback; if the recipient is
  absent, "Unable to deliver" + support.

### Batch 6 — completion / verification (policy-stated)

- Delivery PIN: 4-digit, shown in the sender's app and shared with the recipient, who gives
  it to the rider; rider enters it to conclude the trip with a confirmation. PIN is drop-off
  only (not pickup), optional, and — important for Ghana cash habits — available only with
  digital payment methods, not cash.
- No package insurance: loss/damage/theft of the item is not covered. Damage claim = photo +
  description within 3 business days, remedy is a refund of the delivery cost only.
- Undeliverable package: return to sender at sender's cost; if return is impossible it may be
  left at the pickup location, a Greenlight Hub where one exists, or the delivery
  address/safe place by agreement; redelivery/disposal costs also fall on the sender
  (fraud/negligence by the rider excepted).
- Sender cancelling attracts a cancellation fee under Uber's general cancellation policies
  (amount not stated on the pages found — Ghana figure still unknown).

### Ghana market context (Sept–Oct 2026 sources)

- App couriers in Ghana (Yango Delivery, Bolt Send, Uber Courier): price shown in-app before
  booking; none of the three Ghana pages offers cash-on-delivery collection — sellers must
  take MoMo before handover. Project Delivery's README already promises COD: that is a real
  differentiator, not a copycat feature.
- Local benchmarks: Accra flat-rate courier ~GH₵25 (24h) / GH₵30 (same day); dedicated
  motorbike courier from ~GH₵35 within a zone, with per-delivery proof and COD built in.
- One Accra Uber Courier example (Nov 2026 promo video): quoted GH₵28, settled GH₵22 with a
  discount code; motorbike rider, package in bike storage. Anecdote, not a rate.

### Design implications for Project Delivery

1. PIN verification must work with COD/MoMo, not only card — Uber's digital-payment-only PIN
   is a gap we can beat.
2. Keep the "deliver without PIN" fallback but log it as an exception state, never a silent
   completion.
3. 5-minute recipient wait → sender contact → return-with-fee is a clean rule set to adopt
   and price explicitly.
4. Leave-at-door requires written in-app instruction; capture that consent in the order record.
5. State machine needs: searching, assigned, arriving-pickup, picked-up, en-route,
   arriving-dropoff, delivered (PIN / without-PIN), unable-to-deliver, returning, returned,
   cancelled-by-sender/rider.
6. Liability stance must be decided before launch: Uber disclaims package insurance entirely;
   a Ghanaian platform promising COD + proof of delivery will be expected to do better —
   price the risk or cap declared value.
7. Address immutability after confirm is worth copying (prevents mid-trip rerouting fraud),
   with a support-mediated exception path.

### Still unknown (needs the live run or in-app check later)

- Ghana cancellation fee amount and free-cancel window.
- What the rider card shows in Accra (photo, plate, rating) and ETA behaviour.
- Notification wording/timing; recipient tracking view without an account.
- Whether PIN is actually offered in Ghana and on which payment methods.
- Final charge vs quote behaviour; rating/tip prompts for courier in Ghana.

### Sources for this section

- Uber Help: How does Uber Courier work? / Package delivery FAQ / I had an issue with my
  package delivery / Courier Delivery FAQ (driver side) / Package delivery with Uber
  (driver side)
- Uber Connect Terms and Conditions (Tanzania supplemental terms — closest African terms
  found; Ghana terms not located)
- Uber Developers: Pincode verification guide
- GoldChest GH Uber Ghana guide (Oct 2026); Maxme delivery-for-sellers Ghana guide
  (Sept 2026); Mckot vs Uber/Bolt comparison (June 2026)
