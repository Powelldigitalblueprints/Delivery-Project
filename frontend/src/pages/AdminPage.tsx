/**
 * F4 admin live — pilot cockpit.
 * Real backend contracts (slice 8 + money/claims): rider review, locked
 * codes, force-transition/reassign, without-PIN disposition,
 * contact-reveals, claims queue/decide/pay, reconciliation, COD
 * collections, payout batches, refunds. Each endpoint is permission-
 * gated server-side (no implicit admin shortcut); /auth/me returns
 * roles+permissions for advisory UI gating, 401/403 is surfaced.
 * Board/tasks/dispatch/pricing/audit reads are live endpoints.
 * Remaining gap: rider document access needs a storage provider
 * (501 fail-closed). Mock mode supplies rich SAMPLE data.
 */
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, API_MODE, ApiError } from "../api";
import type {
  AdminBoard, AdminRiderResponse, AuditEntry, ClaimResponse,
  DispatchMonitor,
  CodCollectionResponse, ContactReveal, LockedCodeItem,
  PaymentIntentResponse, PricingConfigResponse, ReconciliationResponse,
  WebhookEventResponse, WithoutPinItem,
} from "../api";
import {
  adminAccessState, claimDaysLeft, claimEntitlement, codSummary,
  deriveAlerts, dispatchStats, forceableTargets, pricingConfigRows,
  reasonValid, reassignNeedsCustodyNote, validateClaimApprove,
} from "../lib/admin";
import { ghs, pesewasFromGhs } from "../lib/pricing";

const AdminMap = lazy(() => import("../components/map/AdminMap"));
type Tab = "board" | "tasks" | "riders" | "money" | "claims" | "config" | "audit";
const TABS: Array<[Tab, string]> = [["board", "Live board"], ["tasks", "Tasks"],
  ["riders", "Riders"], ["money", "Money / COD"], ["claims", "Claims"],
  ["config", "Pricing config"], ["audit", "Audit"]];
const agoLabel = (iso: string | null) => {
  if (!iso) return "—";
  const m = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60e3));
  return m < 1 ? "now" : m < 60 ? `${m}m ago` : `${Math.round(m / 60)}h ago`;
};
const pillCls = (s: string) =>
  ["APPROVED", "DELIVERED", "PAID", "EN_ROUTE"].includes(s) ? "pill"
  : ["REJECTED", "SUSPENDED", "EXPIRED_NO_RIDER"].includes(s) ? "pill grey"
  : "pill amber";

export default function AdminPage() {
  const [tab, setTab] = useState<Tab>("board");
  const [board, setBoard] = useState<AdminBoard | null>(null);
  const [monitor, setMonitor] = useState<DispatchMonitor | null>(null);
  const [boardGap, setBoardGap] = useState<string | null>(null);
  const [riders, setRiders] = useState<AdminRiderResponse[]>([]);
  const [locked, setLocked] = useState<LockedCodeItem[]>([]);
  const [withoutPin, setWithoutPin] = useState<WithoutPinItem[]>([]);
  const [claims, setClaims] = useState<ClaimResponse[]>([]);
  const [recon, setRecon] = useState<ReconciliationResponse | null>(null);
  const [collections, setCollections] = useState<CodCollectionResponse[]>([]);
  const [reveals, setReveals] = useState<ContactReveal[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [pricing, setPricing] = useState<PricingConfigResponse | null>(null);
  const [intents, setIntents] = useState<PaymentIntentResponse[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookEventResponse[]>([]);
  const [auditGap, setAuditGap] = useState<string | null>(null);
  const [selectedTask, setSelectedTask] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [nowMs, setNowMs] = useState(Date.now());

  const load = useCallback(async () => {
    const settle = async <T,>(p: Promise<T>, set: (v: T) => void) => {
      try { set(await p); } catch (e) {
        if (e instanceof ApiError) {
          if (e.code === "ADMIN_BOARD_NOT_AVAILABLE") setBoardGap(e.message);
          else if (e.code === "AUDIT_LOG_NOT_AVAILABLE") setAuditGap(e.message);
          else { setError(e.message); setErrorStatus(e.status); }
        } else setError("Failed to load admin data.");
      }
    };
    await Promise.all([
      settle(api.getBoard(), setBoard),
      settle(api.getDispatchMonitor(), setMonitor),
      settle(api.listAdminRiders(), setRiders),
      settle(api.listLockedCodes(), setLocked),
      settle(api.listWithoutPin(true), setWithoutPin),
      settle(api.listClaims(), setClaims),
      settle(api.getReconciliation(), setRecon),
      settle(api.listCodCollections(), setCollections),
      settle(api.listContactReveals(), setReveals),
      settle(api.listAudit(), setAudit),
      settle(api.getPricingConfig(), setPricing),
      settle(api.listPaymentIntents(), setIntents),
      settle(api.listWebhookEvents(), setWebhooks),
    ]);
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const t = setInterval(() => { setNowMs(Date.now()); void load(); },
      API_MODE === "mock" ? 15000 : 30000);
    return () => clearInterval(t);
  }, [load]);

  const act = async (fn: () => Promise<string>) => {
    setBusy(true); setError(null); setNotice(null);
    try { setNotice(await fn()); await load(); }
    catch (e) {
      setError(e instanceof ApiError ? e.message : "Action failed.");
      if (e instanceof ApiError) setErrorStatus(e.status);
    } finally { setBusy(false); }
  };
  const reasonRef = useRef<HTMLInputElement>(null);
  const needReason = () => {
    if (!reasonValid(reason)) {
      setError("Enter a reason (min 3 characters) — admin actions are audited.");
      // Reason box is at the top, buttons at the bottom: bring the box
      // to the admin instead of failing silently off-screen.
      reasonRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      reasonRef.current?.focus({ preventScroll: true });
      return false;
    }
    return true;
  };

  const alerts = useMemo(() => board ? deriveAlerts(board, nowMs) : [],
    [board, nowMs]);
  const stats = useMemo(() => board ? dispatchStats(board, nowMs) : null,
    [board, nowMs]);
  const cod = useMemo(() => codSummary(collections, nowMs),
    [collections, nowMs]);
  const task = board?.tasks.find((t) => t.taskId === selectedTask)
    ?? board?.tasks[0] ?? null;
  const access = adminAccessState(API_MODE, errorStatus);

  return (
    <main className="wrap wide">
      <h1>Admin — pilot cockpit</h1>
      <div className={access === "denied" ? "warn" : "ok"} role="status">
        {access === "sample" && <><strong>SAMPLE admin data.</strong> Actions
          simulate slice-8 rules locally; nothing is sent.</>}
        {access === "denied" && <><strong>Admin access denied.</strong> Sign in
          with an account holding admin permissions (riders.review,
          deliveries.ops, claims.review, money.reconcile…). The backend
          enforces each permission per endpoint.</>}
        {access !== "sample" && access !== "denied" && <>
          Live board, queues, pricing and audit below; permissions are
          enforced server-side per endpoint.</>}
      </div>
      {error && <div className="warn" role="alert">{error}</div>}
      {notice && <div className="ok" role="status">{notice}</div>}

      <div className="steps" role="tablist" aria-label="Admin sections">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id}
            className={`step tabbtn${tab === id ? " on" : ""}`}
            onClick={() => setTab(id)}>{label}
            {id === "claims" && claims.some((c) => c.status === "SUBMITTED")
              ? ` (${claims.filter((c) => c.status === "SUBMITTED").length})` : ""}
            {id === "board" && alerts.length ? ` (${alerts.length} alerts)` : ""}
          </button>))}
      </div>
      <label>Reason for audited actions
        <input ref={reasonRef} value={reason} onChange={(e) => setReason(e.target.value)}
          placeholder="Required for suspend / force / reassign / unlock / disposition" />
      </label>

      {tab === "board" && (
        <>
          {boardGap && <div className="warn"><strong>Live board gap:</strong>
            {" "}{boardGap}</div>}
          {stats && <div className="grid three">
            <section className="card"><h3>{stats.onlineRiders} riders online</h3>
              <p className="hint">{stats.activeTasks} active tasks · {stats.searching} searching</p></section>
            <section className="card"><h3>Dispatch</h3>
              <p className="hint">{stats.liveOffers} live offers (25s) · {stats.expiredOffers} expired · {stats.declinedOffers} declined</p></section>
            <section className="card"><h3>{alerts.length} alerts</h3>
              <p className="hint">Stale rider &gt;60s · searching &gt;5m · stuck &gt;45m · cash cap</p></section>
          </div>}
          {alerts.map((a) => (
            <div key={a.id} className={a.severity === "critical" ? "warn" : "card"}
              role="alert"><strong>{a.severity.toUpperCase()} — {a.title}.</strong>
              {" "}{a.detail}</div>))}
          {board && <>
            <Suspense fallback={<div className="map-fallback">Loading map…</div>}>
              <AdminMap riders={board.riders} tasks={board.tasks}
                selectedTaskId={task?.taskId ?? null}
                onSelectTask={(id) => { setSelectedTask(id); setTab("tasks"); }} />
            </Suspense>
            <section className="card"><h2>Dispatch monitor</h2>
              <table><thead><tr><th>Task</th><th>Rider</th><th>Ring</th>
                <th>Status</th><th>Expires</th></tr></thead><tbody>
                {board.offers.map((o) => <tr key={o.offerId}>
                  <td>{o.reference}</td><td>{o.riderName}</td>
                  <td>{o.ringM / 1000} km</td>
                  <td><span className={pillCls(o.status)}>{o.status}</span></td>
                  <td>{agoLabel(o.expiresAt) === "now" ? "live" : agoLabel(o.expiresAt)}</td>
                </tr>)}
              </tbody></table>
              <p className="hint">Sequential offers, 25s each, rings 2/4/7 km,
                10-min no-rider expiry (D5). Expired offers re-offer after
                60s cooldown when nobody else is eligible; declines never
                re-offer.</p>
              {monitor && monitor.diagnostics.length === 0 &&
                <p className="hint">No searching tasks — no eligibility
                  diagnostics to show.</p>}
              {monitor?.diagnostics.map((d) => (
                <div key={d.taskId}>
                  <h3>{d.reference ?? d.taskId} — why no offer?
                    {d.pickupArea ? ` (pickup: ${d.pickupArea})` : ""}</h3>
                  <p className="hint">Distance below is rider → pickup
                    (dispatch ring), not the pickup → dropoff trip.</p>
                  <table><thead><tr><th>Rider</th><th>Verdict</th>
                    <th>Location age</th><th>GPS accuracy</th>
                    <th>Rider → pickup</th></tr></thead>
                  <tbody>
                    {d.riders.map((r) => <tr key={r.riderId}>
                      <td>{r.riderName}</td>
                      <td>{r.eligible
                        ? <span className="pill">ELIGIBLE{r.isReoffer ? " (re-offer)" : ""}</span>
                        : r.reasons.join("; ")}</td>
                      <td>{r.locationAgeSeconds === null ? "—"
                        : `${r.locationAgeSeconds}s`}</td>
                      <td>{r.locationAccuracyM === null ? "—"
                        : `±${r.locationAccuracyM} m`}</td>
                      <td>{r.distanceToPickupM === null ? "—"
                        : `${(r.distanceToPickupM / 1000).toFixed(1)} km`}</td>
                    </tr>)}
                  </tbody></table>
                </div>))}
            </section>
          </>}
          <OpsQueues locked={locked} withoutPin={withoutPin} busy={busy}
            onUnlock={(item, codeType) => needReason() && act(async () => {
              const r = await api.unlockCode(item.order_id, codeType, reason);
              return `Unlocked ${codeType} for ${r.reference}.`; })}
            onDisposition={(item, disposition) => needReason() && act(async () => {
              await api.dispositionWithoutPin(item.task_id, disposition, reason);
              return `Without-PIN ${item.reference} → ${disposition}.`; })} />
        </>
      )}

      {tab === "tasks" && (
        <>
          {boardGap && <div className="warn"><strong>Task list gap:</strong>
            {" "}{boardGap} Force/reassign below still work by task ID from
            ops queues in live mode.</div>}
          {board && board.tasks.length === 0 && (
            <section className="card"><p className="hint">
              No active tasks. Expired, cancelled and delivered orders leave
              this list — check My orders for their final status.</p></section>)}
          {board?.tasks.map((t) => (
            <section className="card" key={t.taskId}>
              <div className="row"><h3>{t.reference}</h3>
                <span className={pillCls(t.status)}>{t.status}</span>
                <span className="hint">{t.pickupArea} → {t.dropoffArea} ·
                  {" "}{t.riderName ?? "unassigned"} · {t.paymentMethod} ·
                  fee {ghs(t.deliveryFeePesewas)}
                  {t.codAmountPesewas > 0 && ` · COD ${ghs(t.codAmountPesewas)}`}
                  {" "}· updated {agoLabel(t.updatedAt)}</span>
                <button className="btn ghost" onClick={() => setSelectedTask(t.taskId)}>
                  Detail</button></div>
            </section>))}
          {task && <section className="card">
            <h2>{task.reference} — {task.status}</h2>
            <p className="hint">Declared {ghs(task.declaredValuePesewas)}
              {task.protectionSelected ? " · protection selected" : " · included cover GH₵250"}
              {" "}· created {agoLabel(task.createdAt)}</p>
            <ol className="timeline">
              {task.timeline.map((e, i) => <li key={i} className="done">
                <strong>{e.status}</strong> · {agoLabel(e.at)}
                {e.note && <div className="hint">{e.note}</div>}</li>)}
            </ol>
            <h3>Force transition (audited)</h3>
            {!reasonValid(reason) && <p className="warn" role="alert">
              Type a reason in the box at the top first (min 3 characters) —
              these buttons do nothing without it.</p>}
            <div className="row">
              {forceableTargets(task.status).map((to) => (
                <button key={to} className="btn ghost" disabled={busy}
                  onClick={() => needReason() && act(async () => {
                    const riderId = to === "ASSIGNED"
                      ? board?.riders.find((r) => r.isOnline
                          && !r.activeTaskReference)?.riderId ?? null : null;
                    if (to === "ASSIGNED" && !riderId)
                      return "No idle online rider to force-assign.";
                    const r = await api.forceTransition(task.taskId, to,
                      reason, riderId);
                    return `${task.reference} → ${r.status}.`;
                  })}>→ {to}</button>))}
              {forceableTargets(task.status).length === 0 &&
                <span className="hint">Terminal — no forceable edges.
                  Proof edges are never forceable.</span>}
            </div>
            <h3>Reassign rider</h3>
            <div className="row">
              {board?.riders.filter((r) => r.status === "APPROVED"
                  && r.riderId !== task.riderId).map((r) => (
                <button key={r.riderId} className="btn ghost" disabled={busy}
                  onClick={() => needReason() && act(async () => {
                    const custody = reassignNeedsCustodyNote(task.status)
                      ? reason : null;
                    const res = await api.reassign(task.taskId, r.riderId,
                      reason, custody);
                    return `${task.reference} reassigned (${res.status}).`;
                  })}>{r.name}</button>))}
            </div>
            {reassignNeedsCustodyNote(task.status) &&
              <p className="hint">Parcel in custody — reason doubles as the
                custody handover note (required post-pickup).</p>}
          </section>}
        </>
      )}

      {tab === "riders" && (
        <>
          <p className="hint">Approve/reject/suspend via
            <code> /admin/riders </code>(riders.review). Document review has
            no backend endpoint yet — statuses shown are SAMPLE board data;
            approval does not check documents server-side today.</p>
          {riders.map((r) => {
            const br = board?.riders.find((x) => x.riderId === r.id);
            return <section className="card" key={r.id}>
              <div className="row"><h3>{r.first_name} {r.last_name}</h3>
                <span className={pillCls(r.status)}>{r.status}</span>
                {br && <span className="hint">{br.isOnline ? "online" : "offline"}
                  {" "}· fix {agoLabel(br.lastLocationAt)} · COD held
                  {" "}{ghs(br.codOutstandingPesewas)} / cap {ghs(br.codCapPesewas)}</span>}
              </div>
              {br && <p className="hint">Documents: {br.documents.map((d) =>
                `${d.type} ${d.status}${d.expiresOn ? ` (exp ${d.expiresOn})` : ""}`)
                .join(" · ")}</p>}
              {r.rejection_reason && <p className="hint">Reason: {r.rejection_reason}</p>}
              {r.suspension_effects != null && <p className="hint">
                Suspension effects: {JSON.stringify(r.suspension_effects)}</p>}
              <div className="row">
                {(["approve", "reject", "suspend"] as const).map((a) => (
                  <button key={a} disabled={busy}
                    className={a === "approve" ? "btn" : "btn ghost"}
                    onClick={() => (a === "approve" || needReason()) && act(async () => {
                      const res = await api.reviewRider(r.id, a,
                        reason.trim() || null);
                      return `${r.first_name} → ${res.status}.`;
                    })}>{a}</button>))}
              </div>
            </section>;
          })}
        </>
      )}

      {tab === "money" && (
        <>
          {recon && <div className="grid three">
            <section className="card"><h3>Ledger {recon.ledger_balanced ? "balanced ✓" : "UNBALANCED ✗"}</h3>
              <p className="hint">Debit {ghs(recon.ledger_total_debit_pesewas)} ·
                credit {ghs(recon.ledger_total_credit_pesewas)}</p></section>
            <section className="card"><h3>Escrow {ghs(recon.escrow_held_pesewas)}</h3>
              <p className="hint">Sender COD payable {ghs(recon.sender_cod_payable_pesewas)} ·
                claims reserve {ghs(recon.claims_reserve_pesewas)}</p></section>
            <section className="card"><h3>Rider cash {ghs(cod.outstandingPesewas)}</h3>
              <p className="hint">{cod.overdueCount} overdue ({ghs(cod.overduePesewas)}) ·
                earnings owed {ghs(recon.rider_earnings_owed_pesewas)}</p></section>
          </div>}
          <section className="card"><h2>COD / remit reconciliation</h2>
            <table><thead><tr><th>Rider</th><th>Outstanding</th><th>Cap</th></tr></thead>
              <tbody>{cod.ridersHolding.map((r) => <tr key={r.riderId}>
                <td>{board?.riders.find((x) => x.riderId === r.riderId)?.name ?? r.riderId}</td>
                <td>{ghs(r.pesewas)}</td><td>{r.capPercent}% of GH₵1,000</td>
              </tr>)}</tbody></table>
            <table><thead><tr><th>Collection</th><th>Method</th><th>Outstanding</th>
              <th>Remit due</th></tr></thead><tbody>
              {collections.map((c) => <tr key={c.id}>
                <td>{c.order_id}</td><td>{c.method}</td>
                <td>{ghs(c.outstanding_pesewas)}</td>
                <td>{c.remit_due_at ? agoLabel(c.remit_due_at) : "—"}</td></tr>)}
            </tbody></table>
            <p className="hint">Remit is rider-self only; no admin
              remit-on-behalf or write-off endpoint yet (gap).</p>
            <div className="row">
              <button className="btn" disabled={busy} onClick={() => act(async () => {
                const b = await api.createPayoutBatch(null);
                return `Payout batch ${b.status}: net ${ghs(b.total_net_pesewas)} to ${b.items.length} riders (provider ${b.provider}).`;
              })}>Create payout batch (all riders)</button>
            </div>
            <h3>Bachs payments (F5)</h3>
            <p className="hint">Fulfilment only on signed collection.succeeded.
              Reconciler sweeps pending only and stops on Bachs 403/429.
              Rider payouts stay manual weekly MoMo.</p>
            <div className="row"><button className="btn ghost" disabled={busy}
              onClick={() => act(async () => {
                const r = await api.reconcilePayments();
                return `Reconcile: checked ${r.checked}, captured ${r.captured}, closed ${r.closed}${r.stopped ? ` — ${r.stopped}` : ""}.`;
              })}>Reconcile pending now</button></div>
            <table><thead><tr><th>Reference</th><th>Amount</th><th>Status</th>
              <th>Fee</th><th>Actions</th></tr></thead><tbody>
              {intents.slice(0, 20).map((i) => <tr key={i.id}>
                <td>{i.provider_reference ?? i.id}</td>
                <td>{ghs(i.amount_pesewas)}</td><td>{i.status}</td>
                <td>{ghs(i.actual_fee_pesewas ?? i.estimated_fee_pesewas)}</td>
                <td>{i.status !== "CAPTURED" && <>
                  <button className="btn ghost" disabled={busy} onClick={() =>
                    act(async () => {
                      const r = await api.reverifyPayment(i.id);
                      return `Re-verify: ${JSON.stringify(r)}`; })}>Re-verify</button>{" "}
                  <button className="btn ghost" disabled={busy} onClick={() => {
                    if (!needReason()) return;
                    act(async () => {
                      const r = await api.markPaymentPaid(i.id, reason);
                      return `Marked paid ${r.provider_reference} with evidence.`; });
                  }}>Mark paid (evidence = reason)</button></>}</td></tr>)}
            </tbody></table>
            <p className="hint">Recent webhooks: {webhooks.slice(0, 8)
              .map((w) => `${w.event_type}:${w.status}`).join(" · ") || "none yet"}</p>
            <RefundForm busy={busy} onRefund={(orderId, amount, why) =>
              act(async () => {
                const r = await api.createRefund(orderId, amount, why);
                return `Refund ${r.status}: ${ghs(r.amount_pesewas)} (${r.provider_reference ?? "no ref"}).`;
              })} />
          </section>
        </>
      )}

      {tab === "claims" && claims.map((c) => {
        const e = claimEntitlement(c);
        return <section className="card" key={c.id}>
          <div className="row"><h3>{c.claim_type} claim</h3>
            <span className={pillCls(c.status)}>{c.status}</span>
            <span className="hint">deadline in {claimDaysLeft(c.claim_deadline_at, nowMs)}d
              (3-business-day window, D4)</span></div>
          <p>{c.description}</p>
          <table><tbody>
            <tr><td>Claimed</td><td>{ghs(c.claimed_amount_pesewas)}</td></tr>
            <tr><td>Declared / cover cap</td><td>{ghs(c.declared_value_pesewas)} / {ghs(c.cover_cap_pesewas)}
              {c.protection_selected ? " (protected)" : " (included GH₵250)"}</td></tr>
            <tr><td>Entitlement (goods + fee)</td>
              <td>{ghs(e.goodsPesewas)} + {ghs(e.feeRefundPesewas)} = {ghs(e.totalPesewas)}</td></tr>
            {c.approved_total_pesewas != null && <tr><td>Approved</td>
              <td>{ghs(c.approved_total_pesewas)} (reserve {ghs(c.reserve_draw_pesewas)},
                shortfall {ghs(c.platform_shortfall_pesewas)})</td></tr>}
            <tr><td>Evidence keys</td><td>{c.evidence_photo_keys.join(", ")}
              {" "}<span className="hint">(no signed-URL viewing yet)</span></td></tr>
          </tbody></table>
          <div className="row">
            {c.status === "SUBMITTED" && <button className="btn ghost" disabled={busy}
              onClick={() => act(async () => {
                await api.claimAction(c.id, "start-review", {});
                return "Claim under review."; })}>Start review</button>}
            {["SUBMITTED", "UNDER_REVIEW"].includes(c.status) && <>
              <button className="btn" disabled={busy} onClick={() => {
                const v = validateClaimApprove(c, null, null);
                if (v) { setError(v); return; }
                void act(async () => {
                  const r = await api.claimAction(c.id, "approve", {});
                  return `Approved ${ghs(r.approved_total_pesewas ?? 0)}.`;
                }); }}>Approve full entitlement</button>
              <button className="btn danger" disabled={busy}
                onClick={() => needReason() && act(async () => {
                  await api.claimAction(c.id, "reject", { reason });
                  return "Claim rejected."; })}>Reject</button></>}
            {c.status === "APPROVED" && <button className="btn" disabled={busy}
              onClick={() => act(async () => {
                const r = await api.claimAction(c.id, "pay", {
                  payout_method: "MOMO",
                  payout_reference: reason.trim() || "MANUAL-REF" });
                return `Claim paid (${r.payout_reference}).`;
              })}>Record payout (ref = reason field)</button>}
          </div>
        </section>;
      })}

      {tab === "config" && <section className="card">
        <h2>Pricing / config (read-only)</h2>
        <p className="hint">Live settled config from the backend
          (GET /admin/ops/pricing-config). Values are env-backed;
          restart to change. Guarded edit is not faked here.</p>
        <table><tbody>{pricingConfigRows(pricing).map(([k, v, note]) =>
          <tr key={k}><td>{k}</td><td>{v}</td><td className="hint">{note}</td></tr>)}
        </tbody></table>
      </section>}

      {tab === "audit" && <>
        {auditGap && <div className="warn"><strong>Audit gap:</strong> {auditGap}</div>}
        <section className="card"><h2>Audit log</h2>
          {audit.map((a) => <p key={a.id}><strong>{a.action}</strong> · {a.target}
            {" "}<span className="hint">{a.actor} · {agoLabel(a.at)} — {a.detail}</span></p>)}
          {audit.length === 0 && <p className="hint">No readable audit rows live.</p>}
        </section>
        <section className="card"><h2>Contact reveals (D7)</h2>
          {reveals.map((r) => <p key={r.id}>{r.viewer_role} revealed
            {" "}{r.revealed_fields} <span className="hint">task {r.task_id} ·
            {" "}{agoLabel(r.created_at)} · numbers never shown here</span></p>)}
        </section>
      </>}
    </main>
  );
}

function OpsQueues({ locked, withoutPin, busy, onUnlock, onDisposition }: {
  locked: LockedCodeItem[]; withoutPin: WithoutPinItem[]; busy: boolean;
  onUnlock: (i: LockedCodeItem, c: "PICKUP_CODE" | "DELIVERY_PIN") => void;
  onDisposition: (i: WithoutPinItem,
    d: "ACCEPTED" | "ESCALATED" | "INVALID_PROOF") => void;
}) {
  return <>
    <section className="card"><h2>Locked codes ({locked.length})</h2>
      {locked.map((i) => <div className="row" key={i.order_id}>
        <strong>{i.reference}</strong><span className={pillCls(i.status)}>{i.status}</span>
        <span className="hint">pickup attempts {i.pickup_code_attempts} ·
          PIN attempts {i.delivery_pin_attempts}</span>
        {i.delivery_pin_locked_at && <button className="btn ghost" disabled={busy}
          onClick={() => onUnlock(i, "DELIVERY_PIN")}>Unlock PIN</button>}
        {i.pickup_code_locked_at && <button className="btn ghost" disabled={busy}
          onClick={() => onUnlock(i, "PICKUP_CODE")}>Unlock pickup code</button>}
      </div>)}
      {locked.length === 0 && <p className="hint">None locked.</p>}
    </section>
    <section className="card"><h2>Without-PIN review</h2>
      {withoutPin.map((i) => <div key={i.task_id}>
        <div className="row"><strong>{i.reference}</strong>
          <span className={pillCls(i.disposition ?? "PENDING")}>
            {i.disposition ?? "AWAITING DISPOSITION"}</span>
          <span className="hint">{i.reason} · photo {i.proof_photo_key ?? "—"}</span></div>
        {!i.disposition && <div className="row">
          {(["ACCEPTED", "ESCALATED", "INVALID_PROOF"] as const).map((d) =>
            <button key={d} className="btn ghost" disabled={busy}
              onClick={() => onDisposition(i, d)}>{d}</button>)}
        </div>}
      </div>)}
      {withoutPin.length === 0 && <p className="hint">Queue empty.</p>}
    </section>
  </>;
}

function RefundForm({ busy, onRefund }: { busy: boolean;
  onRefund: (orderId: string, amountPesewas: number, reason: string) => void }) {
  const [orderId, setOrderId] = useState("");
  const [amount, setAmount] = useState("");
  const [why, setWhy] = useState("");
  return <div>
    <h3>Refund (money.refund, capped at escrow held)</h3>
    <div className="row">
      <input aria-label="Order ID" placeholder="Order ID" value={orderId}
        onChange={(e) => setOrderId(e.target.value)} />
      <input aria-label="Amount GH₵" placeholder="GH₵" inputMode="decimal"
        value={amount} onChange={(e) => setAmount(e.target.value)} />
      <input aria-label="Refund reason" placeholder="Reason" value={why}
        onChange={(e) => setWhy(e.target.value)} />
      <button className="btn ghost" disabled={busy || !orderId.trim()
          || !(pesewasFromGhs(amount) > 0) || !reasonValid(why)}
        onClick={() => onRefund(orderId.trim(), pesewasFromGhs(amount), why)}>
        Issue refund</button>
    </div>
  </div>;
}
