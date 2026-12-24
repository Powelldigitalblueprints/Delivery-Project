import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, type RecipientTrackingResponse } from "../api";

/** Recipient tracking shell /t/:token — no account, minimal data (slice 6).
 *  F2 adds the live map + WebSocket; F1 polls the share-link endpoint. */
const LABEL: Record<string, string> = {
  SEARCHING: "Finding your rider", ASSIGNED: "Rider assigned",
  ARRIVING_PICKUP: "Rider is picking up your parcel", PICKED_UP: "Parcel picked up",
  EN_ROUTE: "On the way to you", ARRIVING_DROPOFF: "Rider is arriving",
  UNABLE_TO_DELIVER: "Rider could not reach you", RETURNING: "Returning to sender",
  DELIVERED: "Delivered", RETURNED: "Returned to sender",
  EXPIRED_NO_RIDER: "No rider was available",
};

export default function TrackingPage() {
  const { token = "" } = useParams();
  const [data, setData] = useState<RecipientTrackingResponse | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const load = () => api.getTracking(token)
      .then((d) => { if (live) { setData(d); setError(""); } })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : "Link not valid."); });
    load();
    const id = setInterval(load, 15000); // polling fallback; WS in F2
    return () => { live = false; clearInterval(id); };
  }, [token]);

  if (error && !data) return (
    <main className="wrap"><section className="card">
      <h2>This tracking link is not available</h2>
      <p>It may have expired or been replaced. Ask the sender for a fresh link,
        or contact YenkoPa support. No delivery details are shown here.</p>
    </section></main>
  );
  if (!data) return <main className="wrap"><p className="hint">Loading your delivery…</p></main>;

  return (
    <main className="wrap">
      <div className="hero"><h1>{LABEL[data.status] ?? data.status}</h1>
        <p>{data.reference} · to {data.dropoff_area}, {data.dropoff_city}
          {data.eta_minutes != null && !data.is_terminal &&
            <> · about {data.eta_minutes} min away</>}</p></div>
      {!data.is_terminal && (
        <div className="warn"><strong>Have your 4-digit PIN ready.</strong>{" "}
          Give it to the rider only when your parcel is in your hands — that is
          how we know it reached you. Pay at the door as agreed with the sender.</div>)}
      {data.rider && <section className="card"><h3>Your rider</h3>
        <p><strong>{data.rider.first_name}</strong>
          {data.rider.vehicle_colour && <> · {data.rider.vehicle_colour}</>}
          {data.rider.vehicle_type && <> {data.rider.vehicle_type}</>}
          {data.rider.vehicle_registration && <> · {data.rider.vehicle_registration}</>}</p>
        {data.position && <p className="hint">
          Last location update {data.position.age_seconds}s ago
          {data.position.is_stale && " (signal delayed — rider may still be moving)"}.
          Live map arrives in F2.</p>}
      </section>}
      <section className="card"><h3>Progress</h3>
        <ul className="timeline">
          {data.timeline.map((t) => (
            <li key={t.status + t.at} className="done">
              <strong>{LABEL[t.status] ?? t.status}</strong>
              <div className="hint">{new Date(t.at).toLocaleString()}</div></li>))}
          {!data.is_terminal && <li><strong>Delivered — PIN confirmed</strong></li>}
        </ul></section>
    </main>
  );
}
