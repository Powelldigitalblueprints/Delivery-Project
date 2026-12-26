# YENKOPA Competitive Upgrade Programme

**Decision:** Full competitive upgrade  
**Primary objective:** Quality, reliability and customer experience  
**Launch market:** Accra, Ghana  
**Planning baseline:** 2026-12-26  
**Release policy:** No production deployment, production migration, live payment activation, paid infrastructure change, or production data operation without explicit founder approval.

## 1. Executive direction

YENKOPA will compete as a Ghana-first courier and logistics platform. Its initial advantage should be dependable local execution, accurate pickup and drop-off, transparent pricing, secure handover, reliable rider operations, responsive support, and useful merchant logistics.

Do not attempt to match every adjacent service at launch. Build a reliable courier network in Accra first. Add cargo, intercity, marketplace and food delivery only after the core operation meets measurable quality gates.

Retain the current modular monolith and existing APIs. Prefer additive, backwards-compatible changes. No rewrite or microservice split is justified by the current evidence.

## 2. Competitor benchmark

This is a public-feature benchmark, not a hands-on audit of every app version or every city.

| Competitor | Publicly visible strengths | YENKOPA response |
|---|---|---|
| Bolt Send | Simple parcel booking, upfront price/ETA, live tracking, same-day delivery, presence in multiple Ghanaian cities | Match the simple booking and visibility. Differentiate through Ghana address intelligence, evidence-based handover, COD controls and merchant tools. |
| Yango Delivery | Express courier and broader cargo/business logistics options | Build a clear small-parcel service first, then add scheduled, cargo and business delivery with proper capacity and pricing rules. |
| Uber Courier | Mature courier request and tracking experience, recipient sharing and PIN handover in supported markets | Match clarity, tracking and secure handover. Improve local support, address capture, proof handling and operational transparency. |

Public sources to revalidate before external publication:
- https://bolt.eu/en-gh/rides/features/bolt-send/
- https://delivery.yango.com/gh-en/
- https://www.uber.com/gh/en/item-delivery/

## 3. Repository baseline and evidence

Latest inspected main commit: `79791ad57b4ed5be8f4dcb942476fb2cfa6c4d04` (2026-12-26).

Existing foundations confirmed in the repository:
- FastAPI modular monolith, PostgreSQL/PostGIS migrations, courier quote/confirm, shared delivery tasks, rider onboarding, dispatch offers, tracking share links and WebSocket/polling, claims/admin operations, COD/ledger, payment provider abstraction, React/Vite PWA, customer booking, rider workflow and admin cockpit.
- PR #35 improved dispatch UX, Teshie/Nungua presets, custom-pin labelling, admin action reasons and rider active-vehicle warnings.
- PR #36 added dispatch eligibility diagnostics, immediate offer attempts on order confirmation/online/location changes and a re-offer cooldown.
- PR #37 added location accuracy metadata, rejection of poor/out-of-Ghana fixes, manual pin fallback and location diagnostics.
- PR #38 added sender-only pickup-code and delivery-PIN reissue with old-code invalidation, limits and cooldown.
- Migration head in code is `0015_code_reissue`. Previously recorded staging DB revision was `0014_claims_admin_ops`, so staging migration parity must be checked before testing code that depends on migration 0015.
- Storage currently fails closed. `backend/app/modules/storage.py` returns `STORAGE_NOT_CONFIGURED` for all provider settings. Upload presign endpoints exist, but no usable private storage provider is implemented.
- Courier pricing uses a haversine estimate multiplied by a configured road factor. A `DistanceProvider` interface exists. A road-routing provider has not been selected.
- Bachs integration has a provider abstraction and configuration gates, but live credentials, transport behaviour and real payment proof have not been verified. MoMo is correctly hidden unless Bachs is enabled.
- Merchant registration and branch APIs exist. The frontend route tree currently has no merchant portal page. Bulk order import, merchant order management and merchant settlement UX are not evidenced as complete.
- The current frontend is a PWA. Rider code documents that reliable background location requires a native wrapper such as Capacitor. The current rider screen expects foreground use.
- PostGIS integration tests are conditional on `TEST_POSTGRES_URL`. The test file explicitly skips when it is absent.
- API health, latest staging API commit, latest staging DB revision and full end-to-end staging flow require fresh verification. Do not infer health from Render's Live label alone.
- Existing runbook text contains older migration and hosting assumptions. Reconcile it with the actual Render staging arrangement before using it for a release.

## 4. Competitive gap analysis

Priority definitions: P0 blocks a trustworthy controlled pilot. P1 materially improves quality and repeat use. P2 supports expansion after the Accra operation is stable.

| Workstream | Current position | Gap / risk | Priority |
|---|---|---|---|
| Customer booking | Courier booking, quote, map pin, Ghana address fields and order history exist | Improve address verification, quote explanation, saved places, recipient communication and recovery from failed booking | P1 |
| Rider operations | Onboarding, vehicle, online state, GPS heartbeat, offers, job stages, codes, COD and earnings foundations exist | Background location, offline recovery, battery/network handling, safety workflow, document/proof uploads and real-device testing | P0/P1 |
| Dispatch | Sequential offers, PostGIS candidate search, eligibility diagnostics, GPS quality checks and re-offer logic exist | Real traffic-aware ETA, zone/capacity rules, dispatch observability, load/fairness testing and operational fallback | P0/P1 |
| Tracking | Share links, WebSocket and polling fallback exist | Verify real-device freshness, reconnect behaviour, privacy minimisation, notifications and ETA calibration | P0/P1 |
| Pricing | Configurable quote snapshot and fare calculation exist | Current road distance is approximate. Add route-backed distance/ETA and test fare fairness against real Accra journeys | P0 |
| Payments and finance | Ledger, payment intents, webhook handling, COD collection/remittance, refunds and reconciliation foundations exist | Bachs live integration and reconciliation proof remain unverified. Manual payout controls and real settlement process need validation | P0 |
| Storage and evidence | Presign contract and upload purposes exist | No provider implementation. Proof photos, rider documents and claim evidence cannot be safely uploaded yet | P0 |
| Merchant services | Merchant application and branch APIs exist | No merchant portal evidenced. No bulk orders, batch status, merchant billing, branch roles or export workflow | P1 |
| Customer support | Claims and admin support foundations exist | Customer-facing ticket intake, case status, response targets and escalation workflow need completion | P1 |
| Analytics and quality | Admin operations cockpit exists | Add reliable operational KPIs, incident reporting, cohort/merchant views and service-quality dashboards | P1 |
| Product expansion | Courier pilot is the active scope | Cargo, scheduled/intercity, pickup points, marketplace and food are not first-pilot requirements | P2 |

## 5. Technical specifications

### 5.1 Architecture and compatibility rules
- Keep the FastAPI modular monolith and existing domain boundaries.
- Keep courier orders and future marketplace orders distinct, sharing the existing delivery-task abstraction where appropriate.
- Keep money in integer pesewas and preserve append-only balanced ledger rules.
- Keep all payment, dispatch, code reissue and booking operations idempotent and race-safe.
- Use database migrations only when required. Migrations must be additive where possible, tested against a disposable PostgreSQL/PostGIS database and applied to staging before any production proposal.
- Preserve existing API contracts. Version or extend response schemas compatibly.
- Do not introduce Redis, microservices, a new frontend framework or a new payment provider without a measured requirement.

### 5.2 Customer experience
- Provide saved pickup/drop-off places with owner-scoped access.
- Capture map pin, GhanaPost GPS when supplied, area, landmark, house/building details and recipient contact.
- Show the exact quote breakdown, payer, COD amount, protection terms, quote expiry and cancellation rules before confirmation.
- Add clear delivery choices only when the operating model can fulfil them: immediate, scheduled and standard-window service.
- Add recipient SMS status events and accessible tracking without requiring recipient registration.
- Provide booking recovery, cancellation eligibility and customer support entry points.

### 5.3 Routing, dispatch and ETA
- Implement a routing adapter behind the existing distance-provider boundary. Do not hardwire a provider into quote/confirm.
- Compare at least two routing providers for Accra road coverage, Ghana availability, traffic support, map matching, API limits, pricing, caching and service terms before selecting one.
- Store route distance, duration, provider, timestamp and route version in quote snapshot/audit metadata.
- Never silently replace an unavailable road route with a misleading exact-looking estimate. Use an explicitly labelled fallback estimate or fail quote generation according to product policy.
- Dispatch ranking should consider eligibility first, then pickup ETA/distance, vehicle fit, idle time and configurable fairness. Keep the current one-active-delivery invariant.
- Add diagnostics for no eligible riders, stale location, poor GPS accuracy, missing active vehicle, COD cap, distance ring and expired offers.
- Load-test concurrent accept attempts, offer expiry, retries and duplicate events against PostgreSQL.

### 5.4 Rider experience and safety
- Build a native Android delivery shell or Capacitor wrapper only after PWA workflow stabilisation. It must support permission education, foreground service/background location, FCM push, reconnect, queued location updates and battery-aware heartbeat.
- Do not claim continuous tracking when the operating system has suspended location updates. Show last update time and stale status.
- Add proof-of-pickup and proof-of-delivery upload after private storage is live. Require configurable evidence based on parcel type and exception path.
- Add incident/emergency reporting, rider support contact, route safety notes and clear data-use notices.
- Test on lower-cost Android devices and variable mobile networks in Accra.

### 5.5 Private storage and evidence
- Select an S3-compatible private object storage provider after reviewing cost, Ghana access latency, lifecycle rules, data location, signed URL support and access logging.
- Implement provider-specific presigned upload/download behind `StorageProvider`.
- Validate MIME type, extension, size, owner, purpose and expiry. Use server-side verification or quarantine before accepting a file as trusted evidence.
- Keep rider identity documents private. Never expose permanent public URLs.
- Add access audit, retention policy, deletion workflow and malware/content scanning strategy.
- Preserve fail-closed behaviour when provider configuration is missing.

### 5.6 Payments and financial operations
- Complete Bachs transport only against the provider's current API specification and sandbox/live credentials supplied securely by the founder.
- Verify checkout creation, status retrieval, signed webhook, duplicate delivery, replay, underpayment, overpayment, timeout, refund, fee breakdown and settlement reporting.
- Keep COD cash and MoMo flows separately reconciled.
- Require idempotency keys and immutable ledger entries for every financial event.
- Keep rider payouts manual until payout approval, beneficiary verification, reconciliation and audit are proven.
- Maintain payment kill switch and keep MoMo hidden unless provider health and configuration checks pass.
- Do not perform real-money tests without separate explicit approval and a capped test plan.

### 5.7 Merchant platform
- Add a merchant PWA area with owner and branch-scoped roles.
- Build onboarding status, branch management, pickup settings, service hours and contacts.
- Add single and bulk delivery creation, CSV template/import validation, per-row errors, batch tracking and downloadable reports.
- Add merchant COD receivables, remittance reconciliation, invoices and delivery fee statements.
- Add API keys only after scopes, rotation, rate limits, audit, revocation and webhook signing are designed.
- Enforce tenant isolation in every query and test cross-merchant access denial.

### 5.8 Support and quality operations
- Add customer-facing issue intake linked to order/task and claim evidence.
- Define severity, acknowledgement target, owner, escalation, status history and closure reason.
- Admin dashboard KPIs: quote-to-book conversion, rider acceptance time, pickup delay, delivery duration, on-time rate, failed delivery rate, claims per 100 deliveries, COD outstanding, refund time, support first response and rider utilisation.
- Track service quality by zone, time window, merchant and vehicle class without exposing unnecessary personal data.

## 6. Delivery priorities and implementation sequence

### Gate 0: Baseline and environment parity (P0)
1. Confirm main commit, open branches and current CI status.
2. Verify staging frontend commit and API commit separately.
3. Verify API health endpoints, DB revision and migration 0015 on staging only.
4. Establish disposable PostgreSQL/PostGIS CI service and make the PostGIS test lane required.
5. Run customer, rider, admin and unauthenticated access checks against staging.
6. Create an end-to-end test matrix and test accounts/data reset procedure.

### Gate 1: Core pilot reliability (P0)
1. Implement private storage provider and upload verification.
2. Complete Bachs sandbox integration, then separate live proof only after approval.
3. Verify SMS sender approval, templates, delivery status and retry behaviour.
4. Complete quote-to-delivery-to-COD reconciliation tests.
5. Add idempotency, concurrency, webhook replay and worker restart tests.
6. Run Android device tests for rider GPS and job recovery.

### Gate 2: Customer and rider quality (P1)
1. Route-backed distance and ETA provider evaluation and adapter implementation.
2. Saved addresses and improved Ghana address capture.
3. Recipient notifications and delivery event timeline.
4. Rider native shell/background tracking, push and offline recovery.
5. Proof-of-pickup/delivery, claims evidence and rider safety reporting.

### Gate 3: Merchant capability (P1)
1. Merchant portal and branch-scoped access.
2. Bulk delivery CSV import and batch tracking.
3. Merchant COD/remittance reports and invoices.
4. Merchant API/webhooks after security design and tenant-isolation tests.

### Gate 4: Operations excellence (P1)
1. Customer support case workflow and service targets.
2. Operations KPI dashboard and alerts.
3. Dispatch quality tuning using measured pilot data.
4. Backup/restore drill, incident response and security review.

### Gate 5: Expansion (P2, only after quality gates)
1. Scheduled deliveries.
2. Cargo vehicle classes and capacity-aware matching.
3. Intercity handover and chain-of-custody model.
4. Pickup/drop-off partner locations.
5. Marketplace and food delivery as separate product programmes.

## 7. Acceptance criteria and proposed service targets

Targets below are internal launch goals, not competitor-reported results. Baseline them during the pilot and revise only with recorded evidence.

| Metric | Pilot target |
|---|---:|
| Successful delivery completion | ≥97% |
| On-time delivery within promised window | ≥95% |
| Pickup and delivery proof coverage | 100% of eligible deliveries |
| COD ledger/reconciliation variance | GHS 0 unexplained variance |
| Duplicate financial posting | 0 |
| Customer-visible tracking freshness | ≤30 seconds when rider device/network permits; stale state shown otherwise |
| Critical support acknowledgement | ≤5 minutes during staffed operating hours |
| API availability during staffed pilot hours | ≥99.5% |
| Cross-merchant data leakage | 0 |
| Critical/high unresolved security findings | 0 before public launch |

A target is not considered achieved until measured on a meaningful delivery sample and supported by test or operational evidence.

## 8. GitHub work breakdown

Create issues in this dependency order. Each implementation issue should be delivered in its own feature branch and pull request. Do not combine unrelated workstreams into one large PR.

| Order | Work item | Priority | Dependencies |
|---|---|---|---|
| 1 | Staging parity, health verification and release evidence | P0 | None |
| 2 | Required PostgreSQL/PostGIS CI lane | P0 | 1 |
| 3 | Private storage provider and verified upload workflow | P0 | Provider selection |
| 4 | Bachs sandbox integration and payment contract tests | P0 | Provider API/credentials |
| 5 | SMS sender verification and delivery observability | P0 | Sender approval |
| 6 | End-to-end courier journey and financial reconciliation tests | P0 | 1–5 |
| 7 | Accra routing provider evaluation and adapter | P1 | Provider comparison |
| 8 | Customer saved places and address-quality improvements | P1 | 7 |
| 9 | Rider Android shell, background location and push | P1 | Rider PWA stabilised |
| 10 | Proof-of-delivery and claims evidence workflow | P1 | 3 |
| 11 | Merchant portal, branch roles and tenant isolation | P1 | Merchant API review |
| 12 | Bulk merchant orders, batch tracking and reports | P1 | 11 |
| 13 | Merchant COD settlement and invoices | P1 | 11, finance review |
| 14 | Customer support cases and service-quality dashboard | P1 | 6 |
| 15 | Scheduled/cargo/intercity discovery and separate design | P2 | Pilot metrics |

## 9. Quality gates for every pull request

- Add or update unit and integration tests for changed behaviour.
- Add migration tests and downgrade/rollback review for schema changes.
- Test authorization at API level, not only by hiding frontend routes.
- Test tenant isolation for merchant features.
- Test idempotency, concurrency and replay for booking, dispatch and payments.
- Avoid breaking existing response schemas and routes.
- Run backend tests, frontend typecheck/tests/build and PostGIS integration tests where applicable.
- Include screenshots or test evidence for meaningful UI changes.
- Update API and operational documentation.
- Deploy to staging only after CI passes and the change is approved for staging.
- Production release requires a separate explicit founder approval.

## 10. Release authority and exclusions

This programme authorises planning, repository documentation, issue creation, code changes on feature branches and staging validation when separately agreed. It does not authorise:
- Production deployment or production database migrations.
- Real-money payment activation or live payment testing.
- Paid service upgrades, new subscriptions or infrastructure spend.
- Public launch, city expansion or regulatory representations.
- Destructive changes to existing data or working services.

The founder must approve each production release separately.
