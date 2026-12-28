import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError, type CourierOrderResponse,
  type MerchantBulkQuoteResponse, type MerchantInvoicesResponse,
  type MerchantSettlementsResponse } from "../api";
import { ghs } from "../lib/pricing";
import {
  applicationError, branchError, branchPickup, filterMerchantOrders,
  merchantStatusNext, merchantSummary, merchantTab, parseBulkLines,
  type BulkLineError, type MerchantApplication, type MerchantBranch,
  type MerchantProfile,
} from "../lib/merchant";
import { EmptyState, ErrorState, KpiCard, Skeleton, StatusBadge } from "../components/ui";

const TABS = [["overview", "Overview"], ["deliveries", "Deliveries"],
  ["settlements", "Settlements"], ["bulk", "Bulk quotes"],
  ["branches", "Branches"], ["profile", "Profile"]] as const;
const err = (e: unknown, fallback: string) => e instanceof Error ? e.message : fallback;

/** Merchant workspace — profile/branches, own courier orders, COD
 *  settlements, derived per-order fee rows ("invoices"), and bulk quotes
 *  for approved merchants (quotes only; booking stays one at a time). */
export default function MerchantPage() {
  const [params, setParams] = useSearchParams();
  const tab = merchantTab(params.get("tab"));
  const [profile, setProfile] = useState<MerchantProfile | null | undefined>(undefined);
  const [branches, setBranches] = useState<MerchantBranch[]>([]);
  const [orders, setOrders] = useState<CourierOrderResponse[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [query, setQuery] = useState(""); const [bucket, setBucket] = useState("all");
  const [busy, setBusy] = useState(false);
  const [app, setApp] = useState<MerchantApplication>({
    legal_name: "", display_name: "", business_type: "", contact_phone: "",
    contact_email: "", branch_name: "", address_line_1: "", area: "", city: "Accra",
  });
  const [branch, setBranch] = useState({ name: "", address_line_1: "", area: "", city: "Accra", contact_phone: "", opening_hours_note: "" });
  const [edit, setEdit] = useState({ display_name: "", contact_email: "", contact_phone: "", description: "" });
  const [settlements, setSettlements] = useState<MerchantSettlementsResponse | null>(null);
  const [invoices, setInvoices] = useState<MerchantInvoicesResponse | null>(null);
  const [moneyError, setMoneyError] = useState("");
  const [bulkText, setBulkText] = useState("");
  const [attested, setAttested] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkLocalErrors, setBulkLocalErrors] = useState<BulkLineError[]>([]);
  const [bulkResult, setBulkResult] = useState<
    { lines: number[]; response: MerchantBulkQuoteResponse } | null>(null);

  const load = useCallback(() => {
    setError(""); setMoneyError("");
    api.getMerchant()
      .then((m) => { setProfile(m); setEdit({ display_name: m.display_name,
        contact_email: m.contact_email ?? "", contact_phone: m.contact_phone_e164,
        description: m.description ?? "" });
        api.getMerchantSettlements().then(setSettlements)
          .catch((e) => setMoneyError(err(e, "Could not load settlements.")));
        api.getMerchantInvoices().then(setInvoices)
          .catch((e) => setMoneyError(err(e, "Could not load invoices.")));
        return api.listBranches().then(setBranches).catch(() => setBranches([])); })
      .catch((e) => { if (e instanceof ApiError && e.status === 404) setProfile(null);
        else { setProfile(null); setError(err(e, "Could not load merchant profile.")); } });
    api.listOrders().then(setOrders)
      .catch((e) => { setOrders([]); setError(err(e, "Could not load deliveries.")); });
  }, []);
  useEffect(load, [load]);

  const submitApplication = () => {
    const problem = applicationError(app); if (problem) { setError(problem); return; }
    setBusy(true); setError("");
    api.applyAsMerchant({ ...app, contact_email: app.contact_email || null })
      .then(() => { setNotice("Merchant application submitted — status PENDING review."); load(); })
      .catch((e) => setError(err(e, "Could not submit application.")))
      .finally(() => setBusy(false));
  };
  const submitBranch = () => {
    const problem = branchError(branch); if (problem) { setError(problem); return; }
    setBusy(true); setError("");
    api.addBranch({ ...branch, contact_phone: branch.contact_phone || null,
        opening_hours_note: branch.opening_hours_note || null })
      .then((b) => { setBranches((prev) => [...prev, b]); setNotice(`Branch “${b.name}” added.`);
        setBranch({ name: "", address_line_1: "", area: "", city: "Accra", contact_phone: "", opening_hours_note: "" }); })
      .catch((e) => setError(err(e, "Could not add branch.")))
      .finally(() => setBusy(false));
  };
  const submitEdit = () => {
    if (edit.display_name.trim().length < 2) { setError("Display name is required."); return; }
    setBusy(true); setError("");
    api.updateMerchant({ display_name: edit.display_name.trim(),
        contact_email: edit.contact_email.trim() || null,
        contact_phone: edit.contact_phone.trim() || undefined,
        description: edit.description.trim() || null })
      .then((m) => { setProfile(m); setNotice("Merchant profile updated."); })
      .catch((e) => setError(err(e, "Could not update profile.")))
      .finally(() => setBusy(false));
  };

  const submitBulk = () => {
    if (!profile) return;
    const pickup = branchPickup(branches[0]);
    if (!pickup) { setError("Add a branch in a pilot area first — bulk quotes price from your first branch."); return; }
    if (!attested) { setError("Please attest that none of these parcels contain prohibited items."); return; }
    const parsed = parseBulkLines(bulkText, {
      senderName: profile.display_name, senderPhone: profile.contact_phone_e164,
      pickup, attested });
    setBulkLocalErrors(parsed.errors);
    setBulkResult(null);
    if (parsed.payloads.length === 0) return;
    setBulkBusy(true); setError("");
    api.createBulkQuotes(parsed.payloads)
      .then((response) => setBulkResult({ lines: parsed.lines, response }))
      .catch((e) => setError(err(e, "Could not price those lines.")))
      .finally(() => setBulkBusy(false));
  };

  if (profile === undefined) return <main className="wrap"><h1>Merchant workspace</h1><Skeleton lines={5} /></main>;
  const summary = orders ? merchantSummary(orders) : null;
  const shown = orders ? filterMerchantOrders(orders, query, bucket) : [];

  return (
    <main className="wrap">
      <h1>{profile ? profile.display_name : "Merchant workspace"}</h1>
      <p className="hint">Business deliveries with PIN handover and cash or MoMo on delivery.</p>
      {notice && <div className="card" role="status">{notice}</div>}
      {error && <ErrorState message={error} onRetry={load} />}

      {!profile && (
        <section className="card" aria-label="Merchant application">
          <h2>Apply as a merchant</h2>
          <p className="hint">Tell us about your business and first branch. Review is manual —
            you can book single deliveries while you wait.</p>
          <div className="merchant-form">
            {([["legal_name", "Legal business name"], ["display_name", "Display name"],
              ["business_type", "Business type (e.g. Retail, Pharmacy, Food)"],
              ["contact_phone", "Contact phone (Ghana)"], ["contact_email", "Contact email (optional)"],
              ["branch_name", "First branch name"], ["address_line_1", "Branch address"],
              ["area", "Area (e.g. Osu)"], ["city", "City"]] as const).map(([k, label]) => (
              <label key={k}>{label}
                <input value={app[k] ?? ""} onChange={(e) => setApp({ ...app, [k]: e.target.value })} />
              </label>))}
          </div>
          <p><button className="btn" disabled={busy} onClick={submitApplication}>
            {busy ? "Submitting…" : "Submit merchant application"}</button>{" "}
            <Link className="btn ghost" to="/book">Book a single delivery instead</Link></p>
        </section>
      )}

      {profile && <>
        <div className="card rider-next">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <strong>{profile.legal_name}</strong><StatusBadge status={profile.status} />
          </div>
          <p>{merchantStatusNext(profile.status)}</p>
          {profile.rejection_reason && <p className="warn">Reason: {profile.rejection_reason}</p>}
          <p><Link className="btn" to="/book">Send a delivery</Link></p>
        </div>
        <nav className="row filter-row tabbar" aria-label="Merchant sections">
          {TABS.map(([id, label]) => (
            <button key={id} className={`tabbtn ${tab === id ? "active" : ""}`}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setParams(id === "overview" ? {} : { tab: id })}>{label}</button>))}
        </nav>

        {tab === "overview" && <>
          {!summary && <Skeleton lines={3} />}
          {summary && <div className="grid three dashboard-kpis">
            <KpiCard label="Active deliveries" value={summary.active} hint="Rider assigned or moving" />
            <KpiCard label="Finding rider" value={summary.pending} hint="Searching now" />
            <KpiCard label="Delivered" value={summary.delivered} hint={`of ${summary.total} booked`} />
            <KpiCard label="Branches" value={branches.length} hint="Pickup locations on file" />
            <KpiCard label="Open COD orders" value={summary.openCodOrders}
              hint={`${ghs(summary.openCodCollectablePesewas)} to collect at doors`} />
            <KpiCard label="Delivery fees booked" value={ghs(summary.deliveryFeesPesewas)}
              hint="Across your own orders" />
          </div>}
          <section className="card" aria-label="Settlements and bulk quotes">
            <h2>COD settlements, fee rows & bulk quotes</h2>
            <p>See goods cash collected, remitted and still outstanding for your
              COD orders, plus a per-order fee breakdown derived from each order
              (not a tax invoice). Approved merchants can also price up to 20
              deliveries at once — quotes only, booking is still one at a time.</p>
            <p>
              <button className="btn" onClick={() => setParams({ tab: "settlements" })}>
                View settlements</button>{" "}
              <button className="btn ghost" onClick={() => setParams({ tab: "bulk" })}>
                Price bulk quotes</button>
            </p>
          </section>
        </>}

        {tab === "deliveries" && <>
          <div className="row admin-filters">
            <label>Search<input value={query} placeholder="Reference, status, payment…"
              onChange={(e) => setQuery(e.target.value)} /></label>
            <label>Show<select value={bucket} onChange={(e) => setBucket(e.target.value)}>
              <option value="all">All deliveries</option><option value="active">Active</option>
              <option value="pending">Finding rider</option><option value="completed">Completed</option>
            </select></label>
            <Link className="btn" to="/book">Send a delivery</Link>
          </div>
          {!orders && <Skeleton lines={4} />}
          {orders?.length === 0 && <EmptyState title="No deliveries yet"
            action={<Link className="btn" to="/book">Book your first delivery</Link>}>
            Deliveries you book appear here with live tracking.</EmptyState>}
          {orders && orders.length > 0 && shown.length === 0 &&
            <EmptyState title="No deliveries match">Try a different search or filter.</EmptyState>}
          {shown.map((o) => (
            <article className="card" key={o.id}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>{o.reference}</strong><StatusBadge status={o.status} /></div>
              <table><tbody>
                <tr><td>Delivery fee</td><td>{ghs(o.delivery_fee_pesewas)}</td></tr>
                <tr><td>Payment</td><td>{o.payment_method.replaceAll("_", " ")} · {o.payment_state}</td></tr>
                <tr><td>Collect at door</td><td>{ghs(o.total_collectable_pesewas)}</td></tr>
                <tr><td>Booked</td><td>{new Date(o.created_at).toLocaleString()}</td></tr>
              </tbody></table>
              {!["DELIVERED", "RETURNED", "EXPIRED_NO_RIDER"].includes(o.status) &&
                !o.status.startsWith("CANCELLED") &&
                <p><Link className="btn" to={`/orders/${o.id}/track`}>Track live</Link></p>}
            </article>))}
        </>}


        {tab === "settlements" && <>
          {moneyError && <ErrorState message={moneyError} onRetry={load} />}
          {!settlements && !moneyError && <Skeleton lines={4} />}
          {settlements && <>
            <div className="grid three dashboard-kpis">
              <KpiCard label="Outstanding to you"
                value={ghs(settlements.totals.outstanding_pesewas)}
                hint="Goods cash collected, not yet remitted" />
              <KpiCard label="Collected (goods)"
                value={ghs(settlements.totals.collected_goods_pesewas)}
                hint={`of ${ghs(settlements.totals.expected_goods_pesewas)} expected`} />
              <KpiCard label="Remitted"
                value={ghs(settlements.totals.remitted_pesewas)}
                hint={`across ${settlements.totals.count} COD collection(s)`} />
            </div>
            {settlements.items.length === 0 &&
              <EmptyState title="No COD collections yet">
                When a rider collects cash or MoMo for one of your orders, the
                settlement row appears here with what is still outstanding.
              </EmptyState>}
            {settlements.items.map((row) => (
              <article className="card" key={row.order_id}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{row.reference}</strong><StatusBadge status={row.status} /></div>
                <table><tbody>
                  <tr><td>Method</td><td>{row.method}</td></tr>
                  <tr><td>Expected (goods / total)</td>
                    <td>{ghs(row.expected_goods_pesewas)} / {ghs(row.expected_total_pesewas)}</td></tr>
                  <tr><td>Collected (goods / total)</td>
                    <td>{ghs(row.collected_goods_pesewas)} / {ghs(row.collected_total_pesewas)}</td></tr>
                  <tr><td>Remitted</td><td>{ghs(row.remitted_pesewas)}</td></tr>
                  <tr><td>Outstanding</td><td>{ghs(row.outstanding_pesewas)}</td></tr>
                  <tr><td>Collected at</td>
                    <td>{new Date(row.collected_at).toLocaleString()}</td></tr>
                  {row.remit_due_at && <tr><td>Remit due</td>
                    <td>{new Date(row.remit_due_at).toLocaleString()}</td></tr>}
                </tbody></table>
              </article>))}
          </>}
          <section className="card" aria-label="Derived invoice rows">
            <h2>Fees by order (derived)</h2>
            <p className="hint">Derived from each order's own fee fields and
              identified by its order reference — these are not issued tax
              invoices and carry no invoice number.</p>
            {!invoices && !moneyError && <Skeleton lines={3} />}
            {invoices && invoices.items.length === 0 &&
              <EmptyState title="No orders yet">Fee rows appear once you book a delivery.</EmptyState>}
            {invoices && invoices.items.length > 0 && <table><tbody>
              <tr><th>Reference</th><th>Payment</th><th>Delivery</th>
                <th>Protection</th><th>COD fee</th><th>Total fees</th><th>Booked</th></tr>
              {invoices.items.map((row) => (
                <tr key={row.order_id}>
                  <td>{row.reference}<br /><span className="hint">{row.status}</span></td>
                  <td>{row.payment_method.replaceAll("_", " ")}<br />
                    <span className="hint">{row.payment_state}</span></td>
                  <td>{ghs(row.delivery_fee_pesewas)}</td>
                  <td>{ghs(row.protection_fee_pesewas)}</td>
                  <td>{ghs(row.cod_fee_pesewas)}</td>
                  <td>{ghs(row.total_fees_pesewas)}</td>
                  <td>{new Date(row.created_at).toLocaleDateString()}</td>
                </tr>))}
              <tr className="total"><td>Totals ({invoices.totals.count} orders)</td><td />
                <td>{ghs(invoices.totals.delivery_fee_pesewas)}</td>
                <td>{ghs(invoices.totals.protection_fee_pesewas)}</td>
                <td>{ghs(invoices.totals.cod_fee_pesewas)}</td>
                <td>{ghs(invoices.totals.total_fees_pesewas)}</td><td /></tr>
            </tbody></table>}
          </section>
        </>}

        {tab === "bulk" && <section className="card" aria-label="Bulk quotes">
          <h2>Bulk quotes</h2>
          <p>Price up to 20 COD deliveries at once from your first branch
            {branches[0] ? ` (${branches[0].name}, ${branches[0].area})` : ""}.
            This returns quotes only — nothing is booked or dispatched, and
            each quote expires like a normal quote. Dropoff fees use the
            preset pin for the named area, so confirm the exact address when
            you book.</p>
          {profile.status !== "APPROVED" &&
            <p className="warn">Bulk quotes are for approved merchants.
              Your account is {profile.status} — you can still book single deliveries.</p>}
          <p className="hint">One delivery per line:<br />
            <code>recipient name, dropoff area, dropoff address, phone, COD amount GH₵</code><br />
            Example: <code>Kojo Boateng, Labadi, 4 Beach Road, 0207654321, 150</code></p>
          <label>Quote lines
            <textarea value={bulkText} rows={8} style={{ width: "100%" }}
              placeholder={"Kojo Boateng, Labadi, 4 Beach Road, 0207654321, 150"}
              onChange={(e) => setBulkText(e.target.value)} /></label>
          <label className="row">
            <input type="checkbox" checked={attested}
              onChange={(e) => setAttested(e.target.checked)} />
            I attest none of these parcels contain prohibited items
            (letters, alcohol, medication, dangerous or illegal goods).
          </label>
          <p><button className="btn" disabled={bulkBusy || profile.status !== "APPROVED"}
            onClick={submitBulk}>
            {bulkBusy ? "Pricing…" : "Get bulk quotes"}</button></p>
          {bulkLocalErrors.length > 0 && <div className="warn" role="alert">
            {bulkLocalErrors.map((e) => (
              <p key={`${e.line}-${e.message}`}>Line {e.line}: {e.message}</p>))}
          </div>}
          {bulkResult && <>
            <p role="status">{bulkResult.response.quoted_count} quoted,{" "}
              {bulkResult.response.failed_count} failed.</p>
            {bulkResult.response.items.map((item) => (
              <article className="card" key={item.index}>
                <strong>Line {bulkResult.lines[item.index] ?? item.index + 1}</strong>
                {item.ok && item.quote ? <table><tbody>
                  <tr><td>Delivery fee</td><td>{ghs(item.quote.delivery_fee_pesewas)}</td></tr>
                  <tr><td>COD fee</td><td>{ghs(item.quote.cod_fee_pesewas)}</td></tr>
                  <tr><td>Collect at door</td><td>{ghs(item.quote.total_collectable_pesewas)}</td></tr>
                  <tr><td>Quote expires</td>
                    <td>{new Date(item.quote.expires_at).toLocaleTimeString()}</td></tr>
                </tbody></table>
                : <p className="warn">{item.error_detail ?? "Could not price this line."}</p>}
              </article>))}
          </>}
        </section>}

        {tab === "branches" && <>
          {branches.length === 0 && <EmptyState title="No branches on file">
            Add your pickup branch below.</EmptyState>}
          {branches.map((b) => (
            <article className="card" key={b.id}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>{b.name}</strong><StatusBadge status={b.is_active ? "ACTIVE" : "INACTIVE"} /></div>
              <p>{b.address_line_1}{b.address_line_2 ? `, ${b.address_line_2}` : ""} — {b.area}, {b.city}, {b.region}</p>
              {b.contact_phone_e164 && <p className="hint">Phone: {b.contact_phone_e164}</p>}
              {b.opening_hours_note && <p className="hint">{b.opening_hours_note}</p>}
            </article>))}
          <section className="card" aria-label="Add branch">
            <h2>Add a branch</h2>
            <div className="merchant-form">
              {([["name", "Branch name"], ["address_line_1", "Address"], ["area", "Area"],
                ["city", "City"], ["contact_phone", "Branch phone (optional)"],
                ["opening_hours_note", "Opening hours note (optional)"]] as const).map(([k, label]) => (
                <label key={k}>{label}
                  <input value={branch[k]} onChange={(e) => setBranch({ ...branch, [k]: e.target.value })} />
                </label>))}
            </div>
            <p><button className="btn" disabled={busy} onClick={submitBranch}>
              {busy ? "Adding…" : "Add branch"}</button></p>
          </section>
        </>}

        {tab === "profile" && <section className="card" aria-label="Merchant profile">
          <h2>Business profile</h2>
          <table><tbody>
            <tr><td>Legal name</td><td>{profile.legal_name}</td></tr>
            <tr><td>Business type</td><td>{profile.business_type}</td></tr>
            <tr><td>Status</td><td>{profile.status}</td></tr>
            {profile.registration_number && <tr><td>Registration</td><td>{profile.registration_number}</td></tr>}
            <tr><td>Applied</td><td>{new Date(profile.created_at).toLocaleDateString()}</td></tr>
          </tbody></table>
          <div className="merchant-form">
            {([["display_name", "Display name"], ["contact_email", "Contact email"],
              ["contact_phone", "Contact phone (Ghana)"]] as const).map(([k, label]) => (
              <label key={k}>{label}
                <input value={edit[k]} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} />
              </label>))}
            <label>About your business
              <textarea value={edit.description} rows={3}
                onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></label>
          </div>
          <p><button className="btn" disabled={busy} onClick={submitEdit}>
            {busy ? "Saving…" : "Save profile"}</button></p>
        </section>}
      </>}
    </main>
  );
}
