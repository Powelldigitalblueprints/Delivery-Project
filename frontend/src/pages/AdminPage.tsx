/**
 * Admin shell (F1 placeholders). F4 wires these queues to the real
 * endpoints listed on each card. Nothing here shows sample numbers as if
 * they were live operations data.
 */
const QUEUES: Array<[string, string, string]> = [
  ["Live deliveries board", "Searching > 5 min, stale rider fix, stuck jobs — map + list.", "F4 · admin ops + tracking"],
  ["Rider approvals", "Approve / reject / suspend rider applications.", "F4 · GET /admin/riders, POST /admin/riders/:id/approve"],
  ["Merchant approvals", "Later surface; approvals already exist backend-side.", "Later · GET /admin/merchants"],
  ["Locked codes", "Unlock pickup/PIN codes after failed attempts, with audit.", "F4 · GET /admin/ops/locked-codes"],
  ["Without-PIN review", "Photo + reason completions awaiting disposition.", "F4 · GET /admin/ops/without-pin"],
  ["Force-cancel / reassign", "With reason, audited.", "F4 · POST /admin/ops/deliveries/:id/force-transition|reassign"],
  ["COD reconciliation", "Collections, rider cash caps, remittance shortfalls.", "F4 · GET /admin/money/reconciliation"],
  ["Payout batches & refunds", "Weekly rider payouts; failure refunds.", "F4/F5 · POST /admin/money/payout-batches|refunds"],
  ["Claims queue", "D4 cover claims within the 3-business-day window.", "F4 · GET /admin/claims"],
  ["Contact-reveal audit", "Who saw whose number, when (D7).", "F4 · GET /admin/ops/contact-reveals"],
  ["SMS outbox health", "OTP/PIN/milestone delivery failures.", "F4 · notification outbox"],
  ["Pricing config viewer", "Read-only view of fare/COD/liability config snapshots.", "F4 · quote pricing_snapshot"],
];

export default function AdminPage() {
  return (
    <main className="wrap wide">
      <h1>Admin — pilot cockpit</h1>
      <div className="warn"><strong>F1 shell:</strong> these queues are placeholders.
        Live board, approvals and reconciliation are wired in F4. Role-gated
        access (admin permission) is enforced by the backend; this page must
        never be treated as the security boundary.</div>
      <div className="grid three">
        {QUEUES.map(([title, sub, ref]) => (
          <section className="card" key={title}>
            <h3>{title}</h3><p>{sub}</p>
            <span className="pill grey">{ref}</span>
          </section>
        ))}
      </div>
    </main>
  );
}
