import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type CodeReissueResponse, type CourierOrderResponse } from "../api";
import { ghs } from "../lib/pricing";
import { bucketCounts, orderBucket } from "../lib/customer";
import { EmptyState, KpiCard, Skeleton, StatusBadge } from "../components/ui";

const STATUS_LABEL: Record<string, string> = {
  SEARCHING: "Finding rider", ASSIGNED: "Rider assigned",
  ARRIVING_PICKUP: "Rider coming to pickup", PICKED_UP: "Picked up",
  EN_ROUTE: "On the way", ARRIVING_DROPOFF: "Arriving",
  UNABLE_TO_DELIVER: "Recipient unavailable", RETURNING: "Returning",
  DELIVERED: "Delivered", RETURNED: "Returned",
  CANCELLED_BY_SENDER: "Cancelled", CANCELLED_BY_RIDER: "Cancelled",
  CANCELLED_BY_SYSTEM: "Cancelled", EXPIRED_NO_RIDER: "No rider found",
};

export default function OrdersPage() {
  const [orders, setOrders] = useState<CourierOrderResponse[] | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState(""); const [needsName, setNeedsName] = useState(false); const [saved, setSaved] = useState(false);
  const [reissued, setReissued] = useState<Record<string, CodeReissueResponse>>({});
  const [reissuing, setReissuing] = useState("");
  const [filter, setFilter] = useState<"all"|"active"|"pending"|"completed">("all");
  const [displayName, setDisplayName] = useState("");
  const reissue = (o: CourierOrderResponse) => {
    if (!window.confirm(`Reissue codes for ${o.reference}? The old pickup code and delivery PIN will stop working immediately.`)) return;
    setReissuing(o.id); setError("");
    api.reissueCodes(o.id)
      .then((r) => setReissued((prev) => ({ ...prev, [o.id]: r })))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not reissue codes."))
      .finally(() => setReissuing(""));
  };
  useEffect(() => { api.me().then((m) => { setNeedsName(!m.display_name); setDisplayName(m.display_name ?? ""); }).catch(() => {}); }, []);
  useEffect(() => {
    api.listOrders().then(setOrders)
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load orders."));
  }, []);
  return (
    <main className="wrap">
      <h1>{displayName ? `Welcome, ${displayName.split(" ")[0]}` : "My orders"}</h1>
      <p className="hint">Your deliveries, payment state and live tracking in one place.</p>
      {orders && <div className="grid three dashboard-kpis">
        <KpiCard label="Active" value={bucketCounts(orders).active} hint="Rider assigned or moving"/>
        <KpiCard label="Pending" value={bucketCounts(orders).pending} hint="Finding a rider"/>
        <KpiCard label="Completed" value={bucketCounts(orders).completed} hint="Delivered, returned or closed"/>
      </div>}
      {orders && orders.length>0 && <div className="row filter-row" role="group" aria-label="Filter orders">
        {(["all","active","pending","completed"] as const).map((f)=>
          <button key={f} className={`tabbtn ${filter===f?"active":""}`} onClick={()=>setFilter(f)}>{f}</button>)}
        <Link className="btn" to="/book">Send a Package</Link></div>}
      {needsName && !saved && <div className="card"><strong>Add your name</strong><p className="hint">Shown in the header instead of your phone number.</p><input value={name} onChange={(e) => setName(e.target.value)} placeholder="Full name" autoComplete="name" /> <button className="btn" disabled={name.trim().length < 2} onClick={() => api.updateProfileName(name).then(() => { setSaved(true); window.location.reload(); }).catch((e) => setError(e instanceof Error ? e.message : "Could not save name."))}>Save name</button></div>}
      {error && <div className="warn" role="alert">{error} <Link to="/auth">Sign in</Link></div>}
      {!orders && !error && <Skeleton lines={4}/>}
      {orders?.length === 0 && <EmptyState title="No deliveries yet" action={<Link className="btn" to="/book">Book your first delivery</Link>}>Send your first package and track it here.</EmptyState>}
      {orders && orders.length>0 && orders.filter(o=>filter==="all"||orderBucket(o.status)===filter).length===0 &&
        <EmptyState title={`No ${filter} deliveries`}>Try another filter, or book a new delivery.</EmptyState>}
      {orders?.filter((o)=>filter==="all"||orderBucket(o.status)===filter).map((o) => (
        <article className="card" key={o.id}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <strong>{o.reference}</strong>
            <StatusBadge status={STATUS_LABEL[o.status] ?? o.status}/>
          </div>
          <table><tbody>
            <tr><td>Delivery fee</td><td>{ghs(o.delivery_fee_pesewas)}</td></tr>
            <tr><td>Payment</td><td>{o.payment_method.replaceAll("_", " ")} · {o.payment_state}</td></tr>
            <tr><td>Collect at door</td><td>{ghs(o.total_collectable_pesewas)}</td></tr>
            <tr><td>Booked</td><td>{new Date(o.created_at).toLocaleString()}</td></tr>
          </tbody></table>
          <p className="hint">Codes are shown once at booking. Lost them?
            Reissue new ones — the old codes stop working and the recipient
            gets the new PIN by SMS.</p>
          {reissued[o.id] && (
            <div className="card" role="status">
              <strong>New codes — shown once, save them now</strong>
              <p>Pickup code: <span className="pin">{reissued[o.id].pickup_code}</span></p>
              <p>Delivery PIN: <span className="pin">{reissued[o.id].delivery_pin}</span></p>
              <p className="hint">{reissued[o.id].pin_sms_enqueued
                ? "New PIN sent to the recipient by SMS. "
                : "SMS not sent — share the new PIN with the recipient yourself. "}
                {reissued[o.id].reissues_remaining} reissue(s) left for this order.</p>
            </div>)}
          {!["DELIVERED", "RETURNED", "EXPIRED_NO_RIDER"].includes(o.status) &&
            !o.status.startsWith("CANCELLED") && (
            <p><Link className="btn" to={`/orders/${o.id}/track`}>Track live</Link>{" "}
              <button className="btn ghost" disabled={reissuing === o.id}
                onClick={() => reissue(o)}>
                {reissuing === o.id ? "Reissuing…" : "Lost codes? Reissue"}</button></p>)}
        </article>
      ))}
    </main>
  );
}
