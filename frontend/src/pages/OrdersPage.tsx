import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type CodeReissueResponse, type CourierOrderResponse, type RatingResponse } from "../api";
import { canRateOrder, formatRatingAggregate, RATING_STARS } from "../lib/rating";
import { ghs } from "../lib/pricing";
import { bucketCounts, orderBucket } from "../lib/customer";
import { EmptyState, KpiCard, Skeleton, StatusBadge } from "../components/ui";
import PushOptIn from "../components/PushOptIn";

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
  const [cancelling, setCancelling] = useState("");
  const [claimFor, setClaimFor] = useState("");
  const [claimType, setClaimType] = useState<"DAMAGE"|"LOSS">("DAMAGE");
  const [claimDesc, setClaimDesc] = useState("");
  const [claimAmt, setClaimAmt] = useState("");
  const [claimFile, setClaimFile] = useState<File | null>(null);
  const [claimBusy, setClaimBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [ratings, setRatings] = useState<Record<string, RatingResponse | null>>({});
  const [rateFor, setRateFor] = useState("");
  const [stars, setStars] = useState(5);
  const [rateComment, setRateComment] = useState("");
  const [rateBusy, setRateBusy] = useState(false);
  const cancel = (ord: CourierOrderResponse) => {
    if (!window.confirm(`Cancel delivery ${ord.reference}? A cancel fee may apply if a rider is already on the way.`)) return;
    setCancelling(ord.id); setError("");
    api.cancelOrder(ord.id)
      .then((r) => { setNotice(`Cancelled ${r.reference}${r.cancel_fee_pesewas ? ` — cancel fee ${ghs(r.cancel_fee_pesewas)} (${r.cancel_fee_state})` : ""}.`);
        setOrders((prev) => prev?.map((x) => x.id === ord.id ? { ...x, status: r.status } : x) ?? prev); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not cancel."))
      .finally(() => setCancelling(""));
  };
  const submitClaim = async (ord: CourierOrderResponse) => {
    const amt = Math.round(parseFloat(claimAmt) * 100);
    if (!claimFile || claimDesc.trim().length < 3 || !(amt > 0)) {
      setError("Claim needs a photo, a description and an amount above GH₵0."); return;
    }
    setClaimBusy(true); setError("");
    try {
      const key = await api.uploadClaimEvidence(claimFile);
      const claim = await api.fileClaim(ord.id, { claim_type: claimType,
        description: claimDesc.trim(), claimed_amount_pesewas: amt,
        evidence_photo_keys: [key] });
      setNotice(`Claim submitted for ${ord.reference} — status ${claim.status}.`);
      setClaimFor(""); setClaimDesc(""); setClaimAmt(""); setClaimFile(null);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not submit claim."); }
    finally { setClaimBusy(false); }
  };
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
    api.listOrders().then((list) => {
      setOrders(list);
      // Preload the sender's rating for each delivered order.
      list.filter((o) => canRateOrder(o.status)).forEach((o) => {
        api.getRating(o.delivery_task_id)
          .then((r) => setRatings((prev) => ({ ...prev, [o.id]: r })))
          .catch(() => {});
      });
    }).catch((e) => setError(e instanceof Error ? e.message : "Could not load orders."));
  }, []);
  const openRating = (o: CourierOrderResponse) => {
    const existing = ratings[o.id];
    setStars(existing?.stars ?? 5);
    setRateComment(existing?.comment ?? "");
    setRateFor(o.id);
  };
  const submitRating = async (o: CourierOrderResponse) => {
    setRateBusy(true); setError("");
    try {
      const rating = await api.rateDelivery(o.delivery_task_id, stars,
        rateComment.trim() || null);
      setRatings((prev) => ({ ...prev, [o.id]: rating }));
      setNotice(`Thanks — you rated your rider ${rating.stars} star${rating.stars === 1 ? "" : "s"} for ${o.reference}.`);
      setRateFor("");
    } catch (e) { setError(e instanceof Error ? e.message : "Could not save rating."); }
    finally { setRateBusy(false); }
  };
  return (
    <main className="wrap">
      <h1>{displayName ? `Welcome, ${displayName.split(" ")[0]}` : "My orders"}</h1>
      <p className="hint">Your deliveries, payment state and live tracking in one place.</p>
      <PushOptIn audience="sender" />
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
      {notice && <div className="card" role="status">{notice}</div>}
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
                {reissuing === o.id ? "Reissuing…" : "Lost codes? Reissue"}</button>{" "}
              <button className="btn ghost" disabled={cancelling === o.id}
                onClick={() => cancel(o)}>
                {cancelling === o.id ? "Cancelling…" : "Cancel delivery"}</button></p>)}
          {canRateOrder(o.status) && rateFor !== o.id && (
            <p>{ratings[o.id]
              ? <>Your rating: <strong>{"★".repeat(ratings[o.id]!.stars)}{"☆".repeat(5 - ratings[o.id]!.stars)}</strong>
                  {formatRatingAggregate(ratings[o.id]!.rider_rating_average, ratings[o.id]!.rider_rating_count)
                    && <> · Rider {formatRatingAggregate(ratings[o.id]!.rider_rating_average, ratings[o.id]!.rider_rating_count)}</>}
                  {" "}<button className="btn ghost" onClick={() => openRating(o)}>Update rating</button></>
              : <button className="btn ghost" onClick={() => openRating(o)}>
                  Rate your rider</button>}</p>)}
          {canRateOrder(o.status) && rateFor === o.id && (
            <div className="card">
              <strong>Rate your rider — {o.reference}</strong>
              <p className="hint">One rating per delivery. You can update it later.</p>
              <p role="radiogroup" aria-label="Stars">
                {RATING_STARS.map((n) => (
                  <button key={n} type="button" role="radio" aria-checked={stars === n}
                    aria-label={`${n} star${n === 1 ? "" : "s"}`}
                    className="btn ghost" onClick={() => setStars(n)}>
                    {n <= stars ? "★" : "☆"}</button>))}
              </p>
              <label>Comment (optional)
                <textarea value={rateComment} rows={2} maxLength={1000}
                  onChange={(e) => setRateComment(e.target.value)} /></label>
              <p><button className="btn" disabled={rateBusy}
                onClick={() => submitRating(o)}>
                {rateBusy ? "Saving…" : "Save rating"}</button>{" "}
                <button className="btn ghost" onClick={() => setRateFor("")}>Close</button></p>
            </div>)}
          {["DELIVERED", "RETURNED"].includes(o.status) && claimFor !== o.id && (
            <p><button className="btn ghost" onClick={() => setClaimFor(o.id)}>
              Parcel damaged or lost? File a claim</button></p>)}
          {claimFor === o.id && (
            <div className="card">
              <strong>File a claim — {o.reference}</strong>
              <p className="hint">Photo evidence is required. Claims are
                reviewed against the declared value and cover on this order.</p>
              <label>Claim type{" "}
                <select value={claimType} onChange={(e) => setClaimType(e.target.value as "DAMAGE"|"LOSS")}>
                  <option value="DAMAGE">Damage</option>
                  <option value="LOSS">Loss</option>
                </select></label>
              <label>What happened?
                <textarea value={claimDesc} onChange={(e) => setClaimDesc(e.target.value)} rows={3} /></label>
              <label>Claimed amount (GH₵)
                <input inputMode="decimal" value={claimAmt}
                  onChange={(e) => setClaimAmt(e.target.value)} placeholder="e.g. 120" /></label>
              <label>Evidence photo
                <input type="file" accept="image/*"
                  onChange={(e) => setClaimFile(e.target.files?.[0] ?? null)} /></label>
              <p><button className="btn" disabled={claimBusy}
                onClick={() => submitClaim(o)}>
                {claimBusy ? "Submitting…" : "Submit claim"}</button>{" "}
                <button className="btn ghost" onClick={() => setClaimFor("")}>Close</button></p>
            </div>)}
        </article>
      ))}
    </main>
  );
}
