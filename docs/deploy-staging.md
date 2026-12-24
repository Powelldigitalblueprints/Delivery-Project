# YenkoPa staging deployment runbook

Config only until Abdul approves spend. Nothing in this repo creates
accounts, services, or charges. When he says go, this is the sequence.

## Cost table (pilot, verify at apply time)

| Item | Plan | Approx/month |
|---|---|---|
| Render API web service | starter | $7 |
| Render worker (dispatch + SMS + reconciler) | starter | $7 |
| Render Postgres | basic-256mb | ~$6–19 |
| Netlify frontend | free/starter | $0–19 |
| Domain yenkopa.com + .app | already registered | — |
| Arkesel SMS | per message, ~GH₵0.15–0.25/order | usage |
| Bachs | 3.5% of MoMo collections, no cap | usage |

Pilot envelope: roughly **$20–33/month** before SMS/payment usage.
Free tiers are deliberately not used: free web services sleep (kills
dispatch offers) and free Postgres expires (kills the pilot).

## 1. Render (Abdul's own account — not Powell's, not Collins's)

1. Render dashboard → New → Blueprint → connect
   `Powelldigitalblueprints/Delivery-Project`, branch `main`.
   Render reads `render.yaml`: API, worker, Postgres, region
   Frankfurt (closest Render region to Accra).
2. Before first deploy, fill every `sync: false` env var on BOTH
   services. `DATABASE_URL`: copy the database's internal connection
   string and change the scheme to `postgresql+psycopg://`.
3. Generate secrets locally, paste into Render, never into chat/git:
   `JWT_SECRET_KEY`, `OTP_PEPPER` (≥32 bytes),
   `DELIVERY_CODE_PEPPER` (≥32 bytes), `NOTIFICATION_ENCRYPTION_KEY`
   (Fernet key, command in `backend/.env.example`).
4. Leave `PAYMENT_PROVIDER=fake`, `BACHS_ENABLED=false`,
   `ARKESEL_SANDBOX=true` for the first deploy.
5. Deploy API + worker manually (autoDeploy is off on purpose).

## 2. Migrations 0001–0014

Run once against staging, in order, from a Render shell on the API
service (or locally with the external connection string):

```bash
cd backend
alembic upgrade head   # applies 0001 -> 0014 in sequence
alembic current        # expect 0014_claims_admin_ops
```

- Migration `0010` runs `CREATE EXTENSION IF NOT EXISTS postgis`.
  If Render refuses it, open the database PSQL shell as owner, run
  `CREATE EXTENSION postgis;` manually, then re-run `alembic upgrade head`.
- Roles/permissions are seeded by migrations 0007, 0013, 0014
  (admin role; riders.review, merchants.review, money.*,
  claims.*, deliveries.ops, deliveries.audit). No extra seed step.
- Never run migrations against production from a laptop. Staging
  first, always; production gets the same command after staging passes.

## 3. First admin bootstrap

There is deliberately no self-service admin path.

1. Register Abdul's account through the PWA OTP flow (staging).
2. In the database PSQL shell, grant the seeded admin role:

```sql
INSERT INTO user_roles (user_id, role_id)
SELECT u.id, r.id FROM users u, roles r
WHERE u.phone_number = '<Abdul E.164 number>' AND r.key = 'admin';
```

(Confirm the exact users-table phone column name first with `\d users`.)
3. Log in again; `GET /api/v1/auth/me` must show the admin role and
   permissions, and `/admin` must load the live board.

## 4. Netlify frontend

1. Netlify → Add new site → import the same repo. `netlify.toml`
   sets base `frontend`, build `npm run build`, publish `dist`,
   SPA redirects, security/cache headers.
2. Site env vars: `VITE_API_BASE_URL=https://<api-domain>/api/v1`,
   `VITE_USE_MOCKS=false`. No secrets — VITE_* ships in the bundle.
3. Deploy; confirm deep links work (`/track/<token>` refresh).

## 5. Domain DNS (yenkopa.com / yenkopa.app, Spaceship)

- `yenkopa.com` + `www` → Netlify (A/ALIAS + CNAME per Netlify's
  domain panel; let Netlify issue the TLS certificate).
- `api.yenkopa.com` → Render API custom domain (CNAME per Render).
- `yenkopa.app` → redirect to `https://yenkopa.com` at the registrar
  or Netlify domain alias.
- After DNS: update `CORS_ORIGINS`, `TRACKING_SHARE_BASE_URL`,
  Bachs success/cancel URLs, and `VITE_API_BASE_URL` to the final
  https domains, then redeploy both.

## 6. Bachs webhook setup (after smoke tests pass)

Pilot runs on Powell's Bachs account with separate YenkoPa access:

1. Bachs dashboard → create separate API access for YenkoPa, scopes
   `payments:read/write` + `refunds:read/write` only. Confirm the
   `MOMO_GHS` corridor is enabled.
2. Create a separate webhook endpoint:
   `https://api.yenkopa.com/api/v1/payments/webhooks/bachs`
   Events: `collection.succeeded`, `collection.failed`,
   `collection.underpaid`, `checkout.expired`, `refund.paid`,
   `refund.failed`.
3. Enter `BACHS_API_KEY` + `BACHS_WEBHOOK_SECRET` in Render himself.
4. Flip `PAYMENT_PROVIDER=bachs`, `BACHS_ENABLED=true` on API +
   worker, redeploy. Kill-switch back: `BACHS_ENABLED=false`
   (COD cash keeps running; MoMo options hide).
5. Small live proof only on Abdul's approval: prepaid GH₵16,
   COD-MoMo GH₵10, one refund, kill-switch drill. Confirm the
   actual fee % and settlement timing from the payment breakdown.

## 7. Arkesel SMS

Sender ID `YENKOPA` must be approved and credits loaded before
`ARKESEL_SANDBOX=false`. Keep templates one segment; SMS cost is
material against the GH₵2–6 platform take.

## 8. Smoke tests (staging, in order)

1. `GET /health/live` and `/health/ready` return ok.
2. OTP register/login; `/auth/me` shows roles/permissions.
3. Quote Osu → Labadi: fare matches base GH₵10 + GH₵2/km, min GH₵16.
4. Confirm COD-cash order: pickup code + PIN shown once, recipient
   SMS queued (sandbox), tracking link opens.
5. Test rider: approve in admin, go online, receive offer, accept,
   pickup code, PIN delivery, COD collection recorded.
6. Admin board shows the task, rider, alerts; audit log records views.
7. Worker logs: dispatch sweep, SMS outbox, reconciler all cycling.
8. Bachs proof (step 6) only after 1–7 pass.

## 9. Backup / restore drill (before any real rider)

1. Render Postgres: confirm automated backups are on for the plan.
2. Take a manual `pg_dump` of staging.
3. Restore into a scratch database; run `alembic current` and the
   smoke quote against it. A backup never restored is not a backup.
4. Record dump location + restore time here after the drill.

## 10. Rollback

- Code: Render → service → rollback to previous deploy (API and
  worker together). Netlify → previous deploy → Publish.
- Config: flip `BACHS_ENABLED=false` / `ARKESEL_SANDBOX=true`
  first; that stops money/SMS without stopping COD cash.
- Database: migrations are forward-only in practice. Restore from
  backup into a new database and repoint `DATABASE_URL`; never
  hand-edit production rows to undo a migration.
- DNS: registrar records can point back to the previous host;
  keep TTLs at 300s during launch week.

## Still open before public launch

- Storage provider for rider documents/proof photos (presign
  endpoints fail closed 501 until chosen).
- Capacitor Android shell (rider background location + FCM) —
  hard gate before public launch, not for the pilot.
- Frontend CI + Postgres CI workflow files: prepared as patches
  in `docs/ci-patches/` because the GitHub App cannot push
  workflow files; Abdul adds them via the GitHub web editor.
- ORC/trademark, social handles, Play Console (deferred by Abdul;
  building first).
