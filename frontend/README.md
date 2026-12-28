# YenkoPa frontend (F4 admin live, stacked on F3)

**YenkoPa — let's go well. Pay at the door.**

React + Vite + TypeScript PWA serving four surfaces from one codebase:
customer booking, recipient tracking (`/t/:token`), rider, admin.
Plan: `delivery-project-frontend-deployment-plan-2026-12-23.md`
(F1 shell, F2 maps, F3 rider, F4 admin). Stacked PR: base `feat/f3-rider-job-flow`.
Backend contracts verified against `main` on 2026-12-24
(slices 1/4/5/7 rider + slice 8 admin/claims/money endpoints).

## Run

```bash
cd frontend
npm install
npm run dev        # mock mode by default — SAMPLE banner, OTP 123456
npm test           # vitest unit tests
npm run build      # typecheck + production build to dist/
npm run preview    # serve the build locally
```

## Modes (explicit, banner-visible)

| Env | Meaning |
|---|---|
| dev server + `VITE_USE_MOCKS=true` (explicit opt-in) | In-browser sample data. No network, SMS or payments. Quote math is the real formula. |
| anything else (production build, var missing/other) + `VITE_API_BASE_URL=https://…/api/v1` | Live FastAPI backend (fail-closed: production can never ship mocks). Only point this at staging you intend to exercise. |

No secrets belong in this app or in `.env` files committed to the repo.

## What's built (F1)

- Booking flow: pickup → dropoff (recipient, GhanaPost code, landmark) →
  package (declared value, protection upsell, prohibited-items attestation) →
  quote (fee/ETA, MoMo prepaid / COD cash GH₵2 fee / COD MoMo with sender
  bearing 1.95%) → confirm → delivery PIN + pickup code shown once + tracking link.
- Phone auth UI matching the real backend: register (phone + password) →
  6-digit SMS OTP verify → login. *There is no passwordless OTP-login
  endpoint yet* — flagged, not faked.
- Order list (`GET /courier/orders`) with sender live tracking
  (`/orders/:orderId/track`), recipient tracking (`/t/:token`) with timeline
  + PIN reminder.
- F2 map pin-drop in booking (Leaflet + OpenStreetMap tiles with
  attribution, lazy-loaded chunk): tap/drag pickup & dropoff pins, pilot-zone
  polygon with in/out indicator, route line, road distance (haversine x 1.3)
  + fee/ETA strip using the backend formula, "Use my location" with honest
  permission/timeout errors, reverse-geocoded label via Nominatim
  (debounced, cached, <=1 req/s, attribution; SAMPLE label in mock mode, no
  network). Manual landmark + GhanaPost fields remain.
- F2 live tracking map: pickup/dropoff/rider pins, ETA as a range,
  arriving state, stale-location state (>60 s UI threshold; backend
  `is_stale` at 120 s), status timeline, PIN reminder. Polling every 10 s
  (2 s SAMPLE), upgrading to the backend WebSocket
  (`WS /deliveries/{task_id}/track?share_token=…`) when a response carries
  `task_id`. Mock mode simulates the rider along the route (SAMPLE-labelled,
  OTP 123456 unchanged).
- F3 rider app (`/rider`): onboarding (apply, vehicle, documents, approval
  status), online/offline toggle, location heartbeat every 15 s
  (`POST /riders/me/location`) with stale warning past the backend's 60 s
  dispatch-freshness rule + wake-lock attempt, sequential 25 s offer card
  (countdown, vibration, expiry auto-decline; rings 2/4/7 km, areas/money
  only), full job flow — navigate (Google Maps + OSM deep links) →
  arriving pickup → pickup-code verify → depart/en route → arriving
  dropoff → delivery PIN (attempts-left + lockout UI, backend max 5) →
  without-PIN photo+reason flagged flow (D10) → unable-to-deliver
  (5-min wait timer + contact attempts) / return flow (sender instructs
  return, rider proves hand-back with pickup code). Sender/recipient
  phones reveal only after assignment via the job endpoint, with logged
  notice (D7). COD exact-amount collection at completion, earnings owed /
  fee cash / COD outstanding vs cap (near/at-cap/overdue warnings,
  probation), remittance recording (same day by 22:00), today/week/per-job
  earnings in mock. Mock mode simulates a full SAMPLE job offer→delivered
  incl. COD (pickup code 2468, PIN 1357; decline cascades to a second
  offer; 5-min wait fast-forwarded and labelled).
- F4 admin cockpit (`/admin`, lazy): live board (multi-rider/task OSM map,
  alerts stale>60s/searching>5m/stuck>45m/cash-cap, dispatch monitor),
  task list/detail timeline + force-transition (exhaustive slice-8 edges,
  proof edges never forceable) / reassign (custody note post-pickup),
  rider approve/reject/suspend with suspension effects + document status,
  locked-code unlock, without-PIN disposition, claims queue (D4
  entitlement = min(claimed, cover cap) + fee refund; start-review/
  approve/reject/pay), COD/remit reconciliation + payout batch + refund,
  read-only pricing config, audit + contact-reveals (D7). Role-gated:
  backend enforces one permission per endpoint; 401/403 surfaced.
- PWA: manifest + hand-written service worker caching the shell only —
  API/tracking responses are never cached; booking fails honestly offline.
- Pilot geofence warning (Osu–Cantonments–Labadi–Airport Residential).

## Known gaps / stubs (deliberate)

- Tracking contract gaps for backend: recipient response carries no
  `task_id` (so the recipient page cannot open the WebSocket from the share
  token alone — it polls), and neither tracking response sends
  pickup/dropoff coordinates (live map shows the rider pin only until it
  does; mock provides sample pins). Sender WebSocket needs a non-header
  auth path (browser WebSocket cannot set `Authorization`). Authoritative
  geofence polygon should move server-side (F6).
- OSM public tiles/Nominatim are pilot-volume only; use a dedicated tile
  provider / self-hosted Nominatim before scale (`VITE_TILE_URL`,
  `VITE_NOMINATIM_URL`).
- Rider contract gaps for backend (flagged in UI, not faked): no
  `GET /riders/me/current-job` (app persists `task_id` on accept; terminal
  jobs 404 on the job endpoint so the last transition response is kept for
  the summary); no photo/document upload or presign endpoint (payloads need
  a pre-existing private `storage_key` — live UI asks for an ops-uploaded
  key, mock assigns a SAMPLE key); earnings endpoint is totals-only (no
  today/week/per-job rows live); `JobResponse` carries no code-attempt
  counters/lock state, arriving timestamps, rider earnings or COD-collected
  state (UI parses attempt errors and tracks arrival locally); no rider
  pre-pickup cancel/release endpoint (service exists, no route); rider
  cannot initiate return after unable-to-deliver (sender/system only, by
  design — UI waits and polls).
- Admin backend gaps (flagged in UI, SAMPLE in mock): no live-board/
  task-list/detail/dispatch-monitor/rider-location endpoint; no rider
  document review or signed-URL viewing (storage keys only); no pricing/
  config endpoint (env-only, read-only mirror shown); audit log write-only
  (contact-reveals readable); `/auth/me` returns no permissions for UI
  gating; no admin remit-on-behalf/write-off; payout/refund create-only.
  Paystack live MoMo + webhook proof: **F5**
  (backend MoMo is still a stub; COD-MoMo 1.95% sender fee is display-only
  until backend settlement carries it — `cod_fee_pesewas` is 0 for COD_MOMO).
- Quote ETA is a frontend estimate (backend quote has no ETA field).
- Production deploy, domain, secrets: **F6**. Capacitor rider shell: **F7**
  (launch gate — a PWA cannot track a rider reliably with the screen off).

## Pricing (mirrors backend, unit-tested)

Base GH₵10 + GH₵2/km, minimum GH₵16, distance = haversine × 1.3, no surge.
Rider 85% (min GH₵14). COD cash fee GH₵2 (goods ≤ GH₵500); COD MoMo goods
≤ GH₵2,000, sender bears 1.95%. Included cover GH₵250; protection 3%
(min GH₵5) to GH₵2,000 declared. All money integer pesewas.
