# Routing / ETA (decision D8) — pilot-minimal OSRM

Status: **built, fail-closed, OFF by default.** Nothing calls a routing
server until `ROUTING_PROVIDER=osrm` is set in the deployment
environment. That flip is Abdul's explicit decision, for the terms
reason below.

## What it does when enabled

- **Quotes** (`POST /courier/quotes`, merchant bulk quotes): priced on
  OSRM road distance (`distance_source=OSRM_ROAD`) with
  `eta_minutes`/`eta_source=OSRM_ROAD` from the routed duration. The
  routing result is recorded in the quote's `pricing_snapshot.routing`
  for audit; no migration.
- **Tracking ETA**: OSRM duration from the rider's fresh position to
  the current target (`eta_source=OSRM_ROAD`, `eta_distance_m` set).
  Stale/no position still serves no ETA.
- **Fallback, always labelled**: routing disabled, pacing budget
  spent, timeout, HTTP error, `NoRoute`, malformed or implausible
  route → quotes price on straight-line × road factor
  (`distance_source=HAVERSINE_ROAD_FACTOR`, `eta_minutes=null` — no
  ETA is invented from an unrouted estimate) and tracking ETA is the
  straight-line estimate (`eta_source=STRAIGHT_LINE_ESTIMATE`). The
  UI labels both as straight-line estimates and shows
  "Route © OpenStreetMap contributors, via OSRM" for routed values.
- Fare formula is unchanged (base + per-km, minimum, no surge); only
  the distance input changes when a route is available. Existing
  quotes/orders never reprice.

## Public OSRM demo terms — read before flipping

`https://router.project-osrm.org` is the FOSSGIS-sponsored OSRM demo
server. Its usage policy restricts it to **reasonable, non-commercial
use, at most 1 request per second, no uptime/latency/data
guarantees**, with an identifying User-Agent and visible ODbL/OSRM
attribution; access can be withdrawn at any time. YenkoPa is a
commercial pilot, so the public server is suitable only as a
short, low-volume pilot trial — **not** a production dependency.

Guardrails in code (`backend/app/modules/routing.py`): one shared
provider per process, ~11 m-grid TTL cache (default 300 s), pacing
that falls back instead of queueing/bursting past 1 req/s, 2.5 s
timeout, sanity bounds on distance/duration, coordinates only (no
names/phones/addresses), identifying User-Agent.

Consequences to expect while on the public server: merchant bulk
quotes (up to 20 lines) and busy tracking will mostly fall back to
the labelled straight-line estimate once the pacing budget is spent;
that is by design, not a bug.

## Production path

Self-host OSRM (Ghana extract) or use a commercial provider speaking
the OSRM API, then set:

```
ROUTING_PROVIDER=osrm
ROUTING_BASE_URL=https://<your-osrm-host>
ROUTING_MIN_INTERVAL_SECONDS=<only lower this for your own server>
```

No code change needed. Driving profile only for now — motorcycle
routing, live traffic, route geometry on the map, and dispatch
rider→pickup routing are explicitly out of scope for this slice.

## Config

| Env | Default | Meaning |
|---|---|---|
| `ROUTING_PROVIDER` | `none` | `none` (fail-closed) \| `osrm` |
| `ROUTING_BASE_URL` | `https://router.project-osrm.org` | https only (http://localhost for local self-host) |
| `ROUTING_TIMEOUT_SECONDS` | `2.5` | per-call timeout (0.1–10) |
| `ROUTING_CACHE_TTL_SECONDS` | `300` | route cache TTL (0–3600) |
| `ROUTING_MIN_INTERVAL_SECONDS` | `1.05` | pacing between outbound calls |
