import { useCallback, useEffect, useRef, useState } from "react";
import { api, type OfferResponse } from "../api";
import { ghs } from "../lib/pricing";

/**
 * Rider shell (F1): online toggle + 25s offer card wired to dispatch
 * endpoints (PUT /riders/me/availability, GET /riders/me/offers,
 * POST /dispatch/offers/:id/accept|decline). Job flow, location posting,
 * earnings/COD screens are F3 placeholders — labelled, not faked.
 * Pilot truth: keep this screen on; background location needs Capacitor (F7).
 */
export default function RiderPage() {
  const [online, setOnline] = useState(false);
  const [offer, setOffer] = useState<OfferResponse | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [msg, setMsg] = useState("");
  const [job, setJob] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const poll = useCallback(async () => {
    try {
      const offers = await api.listOffers();
      setOffer(offers[0] ?? null);
    } catch { /* keep last state; ops fallback is a phone call at pilot */ }
  }, []);
  useEffect(() => {
    if (!online) return;
    poll();
    const id = setInterval(poll, 5000);
    return () => clearInterval(id);
  }, [online, poll]);
  useEffect(() => {
    window.clearInterval(timer.current);
    if (!offer) return;
    const tick = () => setSecondsLeft(Math.max(0,
      Math.ceil((new Date(offer.expires_at).getTime() - Date.now()) / 1000)));
    tick();
    timer.current = window.setInterval(tick, 250);
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    return () => window.clearInterval(timer.current);
  }, [offer]);

  async function toggle() {
    try {
      const r = await api.setAvailability(!online);
      setOnline(r.is_online);
      setMsg(r.is_online ? "You are online. Keep this screen on while waiting for offers."
        : "You are offline.");
      if (!r.is_online) setOffer(null);
    } catch (e) { setMsg(e instanceof Error ? e.message : "Could not change availability."); }
  }
  async function respond(accept: boolean) {
    if (!offer) return;
    try {
      const r = await api.respondToOffer(offer.id, accept);
      setOffer(null);
      if (accept) setJob(r.task_id);
      setMsg(accept ? "Job accepted. Head to pickup." : "Offer declined.");
    } catch (e) { setMsg(e instanceof Error ? e.message : "Offer expired."); setOffer(null); }
  }

  return (
    <main className="wrap">
      <h1>Rider</h1>
      <section className="card">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div><strong>{online ? "Online — receiving offers" : "Offline"}</strong>
            <div className="hint">Pilot: keep the app open and screen on. Background tracking comes with the Android app (F7).</div></div>
          <button className={`toggle ${online ? "on" : ""}`} onClick={toggle}
            aria-label={online ? "Go offline" : "Go online"} aria-pressed={online} />
        </div>
        {msg && <p className="hint" role="status">{msg}</p>}
      </section>

      {offer && secondsLeft > 0 && (
        <section className="card" aria-live="assertive">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>New delivery offer</h2><span className="countdown">{secondsLeft}s</span></div>
          <table><tbody>
            <tr><td>Pickup</td><td>{offer.pickup_area ?? "—"}
              {offer.distance_to_pickup_m != null && ` (${(offer.distance_to_pickup_m / 1000).toFixed(1)} km away)`}</td></tr>
            <tr><td>Dropoff</td><td>{offer.dropoff_area ?? "—"}</td></tr>
            <tr><td>Trip</td><td>{offer.trip_distance_m != null ? `${(offer.trip_distance_m / 1000).toFixed(1)} km` : "—"}</td></tr>
            <tr><td>You earn</td><td>{offer.rider_earnings_estimate_pesewas != null ? ghs(offer.rider_earnings_estimate_pesewas) : "—"}</td></tr>
            <tr><td>Collect at door (COD)</td><td>{offer.cod_amount_pesewas ? ghs(offer.cod_amount_pesewas) : "Nothing"}</td></tr>
          </tbody></table>
          <div className="row">
            <button className="btn" onClick={() => respond(true)}>Accept</button>
            <button className="btn danger" onClick={() => respond(false)}>Decline</button>
          </div>
        </section>
      )}
      {online && !offer && !job && <p className="hint">Waiting for offers near you…</p>}

      {job && <section className="card"><h2>Current job</h2>
        <p className="hint">Job flow screens (navigate → arrived → pickup code → depart →
          PIN at door / unable-to-deliver → return) land in F3 against
          /deliveries/:taskId/* endpoints. Task: {job}</p>
        <ol>
          <li>Navigate to pickup (Google Maps deep link — F3)</li>
          <li>Arrived → enter sender pickup code</li>
          <li>Depart → arrived dropoff → recipient PIN</li>
          <li>Collect COD exactly as shown; remit same day by 22:00</li>
        </ol>
        <button className="btn ghost" onClick={() => setJob(null)}>Clear (sample)</button>
      </section>}

      <div className="grid two">
        <section className="card"><h3>Earnings & COD cash</h3>
          <p className="hint">F3: today&apos;s earnings, cash held vs GH₵1,000 cap,
            remittance and payout history (/riders/me/earnings, /riders/me/cod-remittance).</p></section>
        <section className="card"><h3>Onboarding</h3>
          <p className="hint">F3: profile, vehicle, Ghana Card + licence photo upload,
            approval status (/riders/me, /riders/me/vehicles, /riders/me/documents).</p></section>
      </div>
    </main>
  );
}
