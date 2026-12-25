# YenkoPa staging deployment runbook

Config only; nothing in this repo creates accounts, services, or
charges. Abdul chose Netlify free + Render free for the pilot
(2026-12-24) — start with **Free pilot** at the end of this file.
The paid sequence below is the upgrade path.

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
Superseded for the pilot by Abdul's free-tier decision — see
**Free pilot** below for limits and upgrade triggers. This paid
table is the upgrade target.

## 1. Render (the project owner's authorized account)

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

**Free pilot:** the Render free web service has no shell or pre-deploy
command. The API is configured with
`RUN_MIGRATIONS_ON_STARTUP=true`, so its startup hook runs
`alembic upgrade head` before the application begins serving traffic.
Do not run a second migration process while the API is starting.

After startup, verify the revision using the database's external
connection string from a trusted local machine:

```sql
SELECT version_num FROM alembic_version;
```

Expected revision: `0014_claims_admin_ops`. Also inspect Render app
logs for every migration through `0014_claims_admin_ops` and the
application startup completion message. A live deploy status alone
does not prove migrations completed.

- Migration `0010` creates the PostGIS extension. If extension
  creation fails, connect to the staging database as its owner,
  run `CREATE EXTENSION IF NOT EXISTS postgis;`, then allow the API
  startup migration hook to retry.
- Roles and permissions are seeded by migrations 0007, 0013, 0014.
- For a paid deployment, use an explicit one-off migration step
  before starting the API, with the startup migration toggle disabled.
- Never run migrations against production from a laptop. Staging
  first, always. Production requires a separately approved release.

## 3. First admin bootstrap

There is deliberately no self-service admin path.

1. Register the authorized administrator's account through the PWA OTP flow (staging).
2. Render Free has no database shell. Connect to the staging database
   from a trusted local machine using its external connection string,
   then grant the seeded admin role:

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

## Free pilot (Netlify free + Render free — Abdul, 2026-12-24)

### Verified limits (official docs, 2026-12-24)

| Piece | Free limit | What it means for YenkoPa |
|---|---|---|
| Render web | Sleeps after 15 min idle; wake up to ~1 min; 750 instance-hours/workspace/mo; 1 instance; no shell/jobs/disk | First request after sleep is slow — a rider offer created then can miss its 25s window. Keep-warm ping (below) or rider-app warm-up on open. |
| Render worker/cron | Do not exist on free | Dispatch sweep + SMS outbox + Bachs reconciler run as threads in the API (`RUN_WORKERS_IN_PROCESS=true`); they pause while it sleeps. Single-instance guard in code. |
| Render Postgres | 1 GB, **expires 30 days after creation**, 14-day grace, then deleted; no backups | **Day-25 trigger:** export + upgrade/migrate before expiry. Calendar it the day the DB is created. |
| Migrations | No shell, `preDeployCommand` is paid | `RUN_MIGRATIONS_ON_STARTUP=true`: idempotent `alembic upgrade head` before serving; failure = no traffic. |
| Netlify | 300 credits/mo hard limit; prod deploy 15, bandwidth 20/GB, requests 2/10k; custom domain + SSL; 1 concurrent build | ~10 prod deploys/mo leaves traffic headroom; previews free — preview first, publish deliberately. |

Database alternative: **Neon free** (PostGIS supported, 1 GB/project,
scale-to-zero after 5 min, wakes <1s, no expiry) removes the 30-day
cliff; Supabase free pauses after 7 idle days (worse). Default stays
Render free DB per Abdul's instruction; switching is just a new
`DATABASE_URL` (scheme `postgresql+psycopg://`, add `?sslmode=require`
for Neon) + restart (startup migrations rebuild the schema; data
needs a pg_dump/restore if any exists).

Keep-warm: an external uptime pinger hitting `/health/live` every
10 min keeps the instance awake but burns ~720–744 of the 750 free
hours — only viable if no other free service runs in the workspace.
Check the pinger's and Render's terms before relying on it; the
honest alternative is accepting cold starts during a controlled
pilot with known riders (open the rider app a minute before shifts).

### Click sequence (Abdul's accounts, $0)

1. Render → New → Blueprint → connect Delivery-Project `main`.
   Blueprint creates free API + free Postgres (Frankfurt). Note the
   **DB creation date + 25 days** in your calendar immediately.
2. Fill every `sync: false` env var on the API service (secrets
   generated locally, never chat/git). `DATABASE_URL` = internal
   string with scheme `postgresql+psycopg://`.
   Leave `PAYMENT_PROVIDER=fake`, `BACHS_ENABLED=false`,
   `ARKESEL_SANDBOX=true`. Toggles `RUN_WORKERS_IN_PROCESS` and
   `RUN_MIGRATIONS_ON_STARTUP` are already `true` in the blueprint.
3. Deploy. Startup runs migrations 0001–0014; check logs for
   "Startup migrations complete" and "In-process workers started".
   `/health/live` must answer (first hit may take ~1 min).
4. Netlify → Add new site → import repo (reads `netlify.toml`).
   Set `VITE_API_BASE_URL=https://<api>.onrender.com/api/v1` and
   `VITE_USE_MOCKS=false` in the Netlify UI, then deploy.
5. First admin: register via OTP in the PWA, then grant admin via
   the database's external connection string from your laptop
   (SQL in §3) — free plan has no shell, external PSQL is the route.
6. Run the 8 smoke tests (§8). Then Bachs separate access + webhook
   (§6) and the small live proof on Abdul's approval; Arkesel
   sandbox off once YENKOPA sender ID + credits are ready (§7).
7. DNS at Spaceship (§5): yenkopa.com/www → Netlify,
   api.yenkopa.com → Render, yenkopa.app → redirect; update CORS,
   `TRACKING_SHARE_BASE_URL`, Bachs success/cancel URLs.

### Upgrade triggers (any one = move to paid shape above)

- **First real COD money** held for a sender — free DB has no
  backups and an expiry; real ledger money deserves paid Postgres.
- **DB day 25** — export and upgrade/migrate before day-30 expiry.
- **Cold-start complaints** or a missed offer blamed on sleep.
- Netlify credits running out mid-month, or pilot outgrows
  known-rider controlled tests.

Upgrade = starter API + starter worker + paid Postgres (paid table
at top), both free-pilot toggles `false`, explicit migration step
restored. No code change needed beyond env.
