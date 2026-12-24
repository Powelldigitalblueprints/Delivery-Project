# YenkoPa frontend (F2 map pin-drop + live tracking)

**YenkoPa — let's go well. Pay at the door.**

React + Vite + TypeScript PWA serving four surfaces from one codebase:
customer booking, recipient tracking (`/t/:token`), rider, admin.
Plan: `delivery-project-frontend-deployment-plan-2026-12-23.md` (F1 shell, F2 maps).
Backend contracts verified against `main` 6a05127 on 2026-12-24.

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
| `VITE_USE_MOCKS=true` (default dev/preview) | In-browser sample data. No network, SMS or payments. Quote math is the real formula. |
| `VITE_USE_MOCKS=false` + `VITE_API_BASE_URL=https://…/api/v1` | Live FastAPI backend. Only point this at staging you intend to exercise. |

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
- Rider shell: online toggle + 25-second offer card wired to dispatch
  endpoints; job flow/earnings/onboarding labelled F3 placeholders.
- Admin shell: board/queue placeholders mapped to real endpoints (F4).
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
- Rider job flow, location posting, earnings/COD, onboarding docs: **F3**.
- Admin queues wired live: **F4**. Paystack live MoMo + webhook proof: **F5**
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
