# Web Push (VAPID) — setup and behaviour

Push notifications for signed-in users, on top of (never instead of) SMS:

| Event | Who gets it | Opens | TTL / urgency |
| --- | --- | --- | --- |
| `RIDER_OFFER` | the offered rider's devices | `/rider?tab=offers` | offer life (≤25s) / high |
| `RIDER_ASSIGNED` | the sender's devices | `/orders/<id>/track` | 4h / high |
| `DELIVERED` | the sender's devices | `/orders/<id>/track` | 24h / normal |

Payloads contain title/body/order-reference/url only — no phone
numbers, addresses, pickup codes or delivery PINs. Recipients have no
account, so they keep getting SMS only.

## Fail-closed until configured

With any of the three env vars unset, push is fully disabled:
`GET /api/v1/push/config` reports `{"enabled": false}`,
`PUT /api/v1/push/subscriptions` answers `503 PUSH_NOT_CONFIGURED`,
no outbox rows are written, and the push worker loop does not start.
The opt-in card in the app says push is not switched on yet.
Malformed or mismatched keys fail loudly at API startup instead of
silently never delivering.

## One-time setup (Abdul)

1. Generate **one** VAPID key pair on your own machine:

   ```bash
   npx web-push generate-vapid-keys
   ```

   It prints a Public Key (87 chars) and a Private Key (43 chars),
   both base64url. (Python alternative: `pip install py-vapid`, then
   `vapid --gen` writes `private_key.pem`; the backend also accepts
   PEM or base64 DER for the private key. `npx` output is simplest.)

2. In Render → the YenkoPa API service → Environment, set exactly:

   | Variable | Value |
   | --- | --- |
   | `VAPID_PUBLIC_KEY` | the Public Key from step 1 |
   | `VAPID_PRIVATE_KEY` | the Private Key from step 1 (secret — Render only, never git/chat) |
   | `VAPID_SUBJECT` | a contact URI you control, e.g. `mailto:you@yenkopa.com` |

   No frontend env var is needed: the app fetches the public key from
   `GET /push/config` when a user opts in.

3. Redeploy/restart the API (env changes restart it). Startup logs
   either warn that the Web Push loop is not started (vars missing)
   or start it with the other in-process workers. Migration `0016`
   creates `push_subscriptions` + `push_outbox` (startup migrations
   on the free pilot; explicit `alembic upgrade head` otherwise).

4. Smoke test on a real phone: sign in as a rider → Rider dashboard →
   "Turn on offer notifications" → allow. Then book a delivery that
   offers to that rider and confirm the notification arrives with
   the app backgrounded. Repeat as a sender from My orders for
   assigned/delivered.

**Keep the pair stable.** Rotating VAPID keys invalidates every
existing browser subscription; users would have to opt in again
(the app detects a key change and re-subscribes on the next tap).

## How it works

- Opt-in card: Rider dashboard (offers) and My orders
  (assigned/delivered). Permission is requested only from the tap.
  Turning off deletes the backend row and unsubscribes the browser.
- Subscriptions are per browser/device, keyed by endpoint. Signing
  in as a different user on the same browser moves the device to
  that user. Max 10 devices per user.
- The worker only POSTs to recognised push-service hosts
  (`fcm.googleapis.com`, `*.push.services.mozilla.com`,
  `web.push.apple.com`, `*.notify.windows.com`) — the endpoint is
  user-supplied, so this allowlist is the SSRF guard. A `404`/`410`
  from the push service prunes the dead subscription.
- Events write a `push_outbox` row in the same transaction as the
  offer/assignment/delivery, deduped per device+event; the push
  worker (1s poll, in-process on the free pilot) sends via
  `pywebpush`. Expired rows are closed, never sent late — an offer
  push that misses its 25s window is dropped, by design.

## Platform notes

- Android/Chrome and desktop Chrome/Edge/Firefox: works in the
  browser or installed PWA, over HTTPS.
- iPhone/iPad: Web Push needs iOS 16.4+ **and** YenkoPa added to
  the Home Screen; the opt-in card says so when unsupported.
- Push is best-effort (device offline, browser killed, OS battery
  saver). The 25-second offer countdown in the app and SMS remain
  the source of truth; riders should still keep the app open while
  online until push is proven on their handsets.
