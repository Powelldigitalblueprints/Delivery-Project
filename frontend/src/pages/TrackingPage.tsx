import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { formatRatingAggregate } from "../lib/rating";
import { useParams } from "react-router-dom";
import {
  api, API_BASE_URL, API_MODE, type RecipientTrackingResponse,
} from "../api";
import {
  etaRange, etaSourceLabel, formatAge, isArriving, isRoutedSource,
  isStaleAge, OSRM_ATTRIBUTION, positionAgeSeconds,
} from "../lib/geo";
import { openTrackingSocket, trackingSocketUrl } from "../lib/trackingSocket";
import { TRACKING_STAGES, trackingStageIndex } from "../lib/customer";
import { Skeleton, Timeline } from "../components/ui";
import { Link } from "react-router-dom";

const MapView = lazy(() => import("../components/map/MapView"));

/**
 * Live tracking (F2) — recipient share link /t/:token and sender view
 * /orders/:orderId/track share this screen.
 *
 * Transport: polling GET /track/{token} every 10 s (2 s in SAMPLE mode so
 * the simulated rider visibly moves), upgrading to the backend WebSocket
 * (WS /deliveries/{task_id}/track?share_token=…) when a response carries
 * task_id. CONTRACT GAP: today's recipient response has no task_id and no
 * pickup/dropoff coordinates, so live recipient tracking polls and the map
 * shows the rider pin (plus pickup/dropoff pins when the backend/mock
 * provides them). See api/types.ts.
 */
const LABEL: Record<string, string> = {
  SEARCHING: "Finding your rider", ASSIGNED: "Rider assigned",
  ARRIVING_PICKUP: "Rider is picking up your parcel", PICKED_UP: "Parcel picked up",
  EN_ROUTE: "On the way to you", ARRIVING_DROPOFF: "Rider is arriving",
  UNABLE_TO_DELIVER: "Rider could not reach you", RETURNING: "Returning to sender",
  DELIVERED: "Delivered", RETURNED: "Returned to sender",
  EXPIRED_NO_RIDER: "No rider was available",
};

function TrackingScreen({ load, shareToken, audience }: {
  load: () => Promise<RecipientTrackingResponse>;
  shareToken?: string;
  audience: "recipient" | "sender";
}) {
  const [data, setData] = useState<RecipientTrackingResponse | null>(null);
  const [error, setError] = useState("");
  const [nowMs, setNowMs] = useState(Date.now());
  const [wsLive, setWsLive] = useState(false);
  const fetchedAtRef = useRef<number>(Date.now());
  const loadRef = useRef(load);
  loadRef.current = load;
  const terminal = data?.is_terminal ?? false;

  // Polling (always the fallback; paused while the socket is delivering).
  useEffect(() => {
    if (terminal) return;
    let live = true;
    const fetchOnce = () => loadRef.current()
      .then((d) => {
        if (!live) return;
        fetchedAtRef.current = Date.now();
        setData(d); setError("");
      })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : "Link not valid."); });
    fetchOnce();
    if (wsLive) return () => { live = false; };
    const id = setInterval(fetchOnce, API_MODE === "mock" ? 2000 : 10000);
    return () => { live = false; clearInterval(id); };
  }, [wsLive, terminal]);

  // WebSocket upgrade when the backend gives us a task_id (live mode only).
  const taskId = data?.task_id ?? null;
  useEffect(() => {
    if (API_MODE !== "live" || !taskId || !shareToken || terminal) return;
    const close = openTrackingSocket(
      trackingSocketUrl(API_BASE_URL, taskId, shareToken),
      {
        onUpdate: (msg) => {
          fetchedAtRef.current = Date.now();
          setData(msg.data); setError(""); setWsLive(true);
        },
        onClose: () => setWsLive(false), // polling resumes automatically
        onError: () => setWsLive(false),
      });
    return () => { close(); setWsLive(false); };
  }, [taskId, shareToken, terminal]);

  // Tick the "last updated" age every second between updates.
  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  if (error && !data) return (
    <main className="wrap"><section className="card">
      <h2>This tracking link is not available</h2>
      <p>It may have expired or been replaced. Ask the sender for a fresh link,
        or contact YENKOPA support. No delivery details are shown here.</p>
      <p><Link className="btn" to="/track">Enter a tracking link</Link>{" "}
        <Link className="btn ghost" to="/orders">Sender? My orders</Link></p>
    </section></main>
  );
  if (!data) return <main className="wrap"><h1>Tracking your delivery</h1><Skeleton lines={5}/></main>;

  const age = positionAgeSeconds(data.position, nowMs, fetchedAtRef.current);
  const stale = !!data.position && (data.position.is_stale || isStaleAge(age));
  const riderPoint = data.position
    ? { latitude: data.position.latitude, longitude: data.position.longitude }
    : null;
  const targetPoint = data.eta_target === "PICKUP" ? data.pickup : data.dropoff;
  const arriving = !data.is_terminal && isArriving({
    status: data.status, etaMinutes: data.eta_minutes,
    rider: riderPoint, target: targetPoint ?? null,
  });
  const eta = !data.is_terminal && !stale ? etaRange(data.eta_minutes) : null;
  const hasMapPoints = !!(riderPoint || data.pickup || data.dropoff);

  return (
    <main className="wrap">
      <div className="hero"><h1>{LABEL[data.status] ?? data.status}</h1>
        <p>{data.reference} · to {data.dropoff_area}, {data.dropoff_city}
          {eta && <> · about {eta.minMinutes}–{eta.maxMinutes} min away ({etaSourceLabel(data.eta_source)})</>}
          {API_MODE === "mock" && <> · SAMPLE simulated rider</>}</p></div>

      {arriving && (
        <div className="ok" role="status"><strong>Your rider is arriving.</strong>{" "}
          {audience === "recipient"
            ? "Please come to the door with your 4-digit PIN ready."
            : "The recipient should have their 4-digit PIN ready."}</div>
      )}
      {!data.is_terminal && audience === "recipient" && (
        <div className="warn"><strong>Have your 4-digit PIN ready.</strong>{" "}
          Give it to the rider only when your parcel is in your hands — that is
          how we know it reached you. Pay at the door as agreed with the sender.</div>
      )}
      {error && !data.is_terminal && (
        <div className="warn" role="status"><strong>Connection lost.</strong>{" "}
          Showing the last update received; we keep retrying automatically.</div>
      )}
      {stale && !data.is_terminal && (
        <div className="warn" role="status"><strong>Rider signal delayed.</strong>{" "}
          Last location update was {formatAge(age)} — the rider may still be
          moving. We will refresh the map as soon as the signal returns.</div>
      )}

      <section className="card" aria-label="Live map">
        <h3>Live map{API_MODE === "mock" ? " (SAMPLE)" : ""}</h3>
        {hasMapPoints ? (
          <Suspense fallback={<div className="map-fallback">Loading map…</div>}>
            <MapView
              pickup={data.pickup ?? null} dropoff={data.dropoff ?? null}
              rider={riderPoint} riderStale={stale}
              showZone showRoute={!!(data.pickup && data.dropoff)}
              heightPx={360}
              ariaLabel="Live delivery map with pickup, dropoff and rider pins" />
          </Suspense>
        ) : (
          <div className="map-fallback">
            The map appears once your rider is assigned and sharing location.
          </div>
        )}
        <div className="map-meta">
          <span className="pill">P · Pickup</span>
          <span className="pill amber">D · Dropoff</span>
          <span className={`pill ${stale ? "grey" : ""}`}>R · Rider{stale ? " (delayed)" : ""}</span>
          {eta && <span className="pill">ETA {eta.minMinutes}–{eta.maxMinutes} min · {etaSourceLabel(data.eta_source)}</span>}
          {data.position && (
            <span className="pill grey">Location updated {formatAge(age)}</span>
          )}
          <span className="pill grey">
            {wsLive ? "Live connection" : data.is_terminal ? "Final status" : "Updating automatically"}
          </span>
        </div>
        {eta && isRoutedSource(data.eta_source) &&
          <p className="hint">{OSRM_ATTRIBUTION}</p>}
      </section>

      {data.rider && <section className="card rider-card"><div className="rider-avatar" aria-hidden="true">{data.rider.first_name.slice(0,1).toUpperCase()}</div>
        <div><h3>Your rider</h3>
        <p><strong>{data.rider.first_name}</strong>
          {data.rider.vehicle_colour && <> · {data.rider.vehicle_colour}</>}
          {data.rider.vehicle_type && <> {data.rider.vehicle_type}</>}</p>
        {data.rider.vehicle_registration && <p className="plate">{data.rider.vehicle_registration}</p>}
        {formatRatingAggregate(data.rider.rating_average, data.rider.rating_count) &&
          <p className="hint">Rider rating {formatRatingAggregate(data.rider.rating_average, data.rider.rating_count)}</p>}
        {data.position && <p className="hint">
          Last location update {formatAge(age)}
          {stale && " (signal delayed — rider may still be moving)"}.</p>}
        <p className="hint">For safety, contact details are shared only as authorised for this delivery.</p></div>
      </section>}
      <section className="card"><h3>Share & support</h3>
        <div className="row">
          <button className="btn ghost" onClick={() => {
            const url = window.location.href;
            if (navigator.share) void navigator.share({ title: `YENKOPA ${data.reference}`, url }).catch(()=>{});
            else void navigator.clipboard?.writeText(url);
          }}>Share tracking link</button>
          {audience === "sender"
            ? <Link className="btn ghost" to="/orders">My orders & support</Link>
            : <Link className="btn ghost" to="/track">Track another delivery</Link>}
        </div>
        <p className="hint">Share progress, never your delivery PIN. Give the PIN only to the rider at the door.</p>
      </section>
      <section className="card"><h3>Progress</h3>
        <Timeline stages={TRACKING_STAGES} current={trackingStageIndex(data.status)}/>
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

export default function TrackingPage() {
  const { token = "" } = useParams();
  return (
    <TrackingScreen key={token} audience="recipient" shareToken={token}
      load={() => api.getTracking(token)} />
  );
}

export function SenderTrackingPage() {
  const { orderId = "" } = useParams();
  return (
    <TrackingScreen key={orderId} audience="sender"
      load={() => api.getSenderTracking(orderId)} />
  );
}
