import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError, type CourierOrderResponse } from "../api";
import { ghs } from "../lib/pricing";
import {
  applicationError, branchError, filterMerchantOrders, merchantStatusNext,
  merchantSummary, merchantTab,
  type MerchantApplication, type MerchantBranch, type MerchantProfile,
} from "../lib/merchant";
import { EmptyState, ErrorState, KpiCard, Skeleton, StatusBadge } from "../components/ui";

const TABS = [["overview", "Overview"], ["deliveries", "Deliveries"],
  ["branches", "Branches"], ["profile", "Profile"]] as const;
const err = (e: unknown, fallback: string) => e instanceof Error ? e.message : fallback;

/** Phase 5 merchant workspace — existing backend only (profile/branches,
 *  own courier orders, single booking). Bulk/settlements/invoices have no
 *  backend yet and are shown as coming soon, never faked or advertised. */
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

  const load = useCallback(() => {
    setError("");
    api.getMerchant()
      .then((m) => { setProfile(m); setEdit({ display_name: m.display_name,
        contact_email: m.contact_email ?? "", contact_phone: m.contact_phone_e164,
        description: m.description ?? "" });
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
        <nav className="row filter-row" aria-label="Merchant sections">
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
          <EmptyState title="Bulk deliveries, COD settlements & invoices — coming soon">
            Spreadsheet upload, batch booking, settlement reports and invoices are not
            available yet. We will only switch them on when they work end to end —
            today, book deliveries one at a time and track each live.
          </EmptyState>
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
