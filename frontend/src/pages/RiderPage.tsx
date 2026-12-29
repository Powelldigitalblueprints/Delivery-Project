import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { formatRatingAggregate } from "../lib/rating";
import {
  api, ApiError, type EarningsHistoryEntry, type JobResponse,
  type OfferResponse, type RiderDocumentResponse, type RiderDocumentType,
  type RiderEarningsResponse, type RiderProfileResponse,
  type RiderVehicleResponse,
} from "../api";
import { ghs, pesewasFromGhs } from "../lib/pricing";
import QRCode from "qrcode";
import type { CodMomoCheckoutResponse } from "../api";
import {
  JOB_STEPS, RIDER_RULES, codCapLevel, codCapPercent,
  googleMapsDirectionsUrl, isFourDigitCode, isTerminalJob, jobStepIndex,
  locationAgeSeconds, locationIsStale, nextRiderAction, offerExpired,
  offerSecondsLeft, osmDirectionsUrl, parseCodeAttempt, summariseEarnings,
  validateUnableToDeliver, validateWithoutPin,
} from "../lib/rider";
import {
  assessFix, formatCoords, formatDistanceKm, nearestPresetArea,
  type LatLng,
} from "../lib/geo";
import { PRESET_PLACES } from "../lib/geofence";
import { useLocation, useNavigate } from "react-router-dom";
import { RIDER_TABS, riderNextAction, riderTabFromSearch, type RiderTab } from "../lib/riderWorkspace";
import { EmptyState, KpiCard, Skeleton, StatusBadge } from "../components/ui";
import { inferUploadMimeType } from "../lib/upload";
import PushOptIn from "../components/PushOptIn";
import NativeRiderOptIn from "../components/NativeRiderOptIn";
import {
  NATIVE_OPT_IN_STORAGE_KEY, isNativeApp, type NativeFix,
} from "../lib/native";

const MapView = lazy(() => import("../components/map/MapView"));

interface RiderFix extends LatLng {
  accuracyM: number | null; at: number; source: "GPS" | "MANUAL" | "SAMPLE";
}

const TASK_KEY = "yenkopa.rider_task_id";
const isMock = api.mode === "mock";
const errMsg = (e: unknown) =>
  e instanceof Error ? e.message : "Something went wrong.";

/**
 * Rider app (F3): onboarding/status, online toggle + location heartbeat,
 * 25s sequential offer, full job flow (navigate -> arriving pickup ->
 * pickup code -> en route -> arriving dropoff -> PIN / without-PIN
 * photo+reason flagged -> unable/return), phone reveal after assignment
 * only (logged, D7), COD collection + remit/cap, earnings.
 * Pilot: keep screen on; background location needs Capacitor (F7).
 */
export default function RiderPage() {
  const location = useLocation(); const navigate = useNavigate();
  const [tab, setTabState] = useState<RiderTab>(() => riderTabFromSearch(location.search));
  const setTab = (t: RiderTab) => { setTabState(t);
    navigate(t === "dashboard" ? "/rider" : `/rider?tab=${t}`, { replace: true }); };
  useEffect(() => { setTabState(riderTabFromSearch(location.search)); }, [location.search]);
  const [profile, setProfile] = useState<RiderProfileResponse | null>(null);
  const [noProfile, setNoProfile] = useState(false);
  const [vehicles, setVehicles] = useState<RiderVehicleResponse[]>([]);
  const [documents, setDocuments] = useState<RiderDocumentResponse[]>([]);
  const [online, setOnline] = useState(false);
  const [offer, setOffer] = useState<OfferResponse | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [job, setJob] = useState<JobResponse | null>(null);
  const [earnings, setEarnings] = useState<RiderEarningsResponse | null>(null);
  const [history, setHistory] = useState<EarningsHistoryEntry[] | null>(null);
  const [msg, setMsgState] = useState("");
  const [msgIsError, setMsgIsError] = useState(false);
  const msgRef = useRef<HTMLParagraphElement | null>(null);
  const setMsg = (m: string) => { setMsgState(m); setMsgIsError(false); };
  // Feedback must be visible on every tab (Profile included): scroll
  // the global banner into view whenever a new message lands.
  useEffect(() => {
    if (msg) msgRef.current?.scrollIntoView({ block: "nearest" });
  }, [msg]);
  const [busy, setBusy] = useState(false);
  const [lastFixAt, setLastFixAt] = useState<number | null>(null);
  const [fix, setFix] = useState<RiderFix | null>(null);
  const [manualPin, setManualPin] = useState<LatLng | null>(null);
  const manualRef = useRef<LatLng | null>(null);
  manualRef.current = manualPin;
  const [fixError, setFixError] = useState("");
  const [nowMs, setNowMs] = useState(Date.now());
  const [arrivedDropoffAt, setArrivedDropoffAt] = useState<number | null>(null);
  // Native app only: rider opted in to FCM alerts + background GPS.
  const [nativeOptedIn, setNativeOptedIn] = useState(
    () => isNativeApp()
      && localStorage.getItem(NATIVE_OPT_IN_STORAGE_KEY) === "1");
  const nativeLastPostRef = useRef(0);
  const offerIdRef = useRef<string | null>(null);

  const loadEarnings = useCallback(async () => {
    try { setEarnings(await api.getEarnings()); } catch { /* no profile yet */ }
    try { setHistory(await api.getEarningsHistory()); }
    catch { setHistory(null); } // live gap: totals only
  }, []);

  const loadJob = useCallback(async (taskId: string) => {
    const j = await api.getJob(taskId);
    setJob(j);
    if (j.status === "ARRIVING_DROPOFF")
      setArrivedDropoffAt((prev) => prev ?? Date.now());
    return j;
  }, []);

  useEffect(() => {
    (async () => {
      try {
        setProfile(await api.getRiderProfile());
        setVehicles(await api.listVehicles().catch(() => []));
        setDocuments(await api.listDocuments().catch(() => []));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setNoProfile(true);
      }
      await loadEarnings();
      const saved = localStorage.getItem(TASK_KEY);
      if (saved) {
        try { await loadJob(saved); setOnline(true); }
        catch { localStorage.removeItem(TASK_KEY); }
      }
      if (!saved) {
        // Recover the active job from the backend after a restart
        // (GET /riders/me/current-job); 404 simply means no job.
        try {
          const current = await api.getCurrentJob();
          setJob(current); setOnline(true);
          localStorage.setItem(TASK_KEY, current.task_id);
        } catch { /* no current job */ }
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  /* Offer polling while online, not on a job (sequential, D5) */
  useEffect(() => {
    if (!online || job) return;
    let stop = false;
    const poll = async () => {
      try {
        const offers = await api.listOffers();
        if (!stop) setOffer(offers[0] ?? null);
      } catch { /* keep last state; ops phone call is pilot fallback */ }
    };
    poll();
    const id = setInterval(poll, 4000);
    return () => { stop = true; clearInterval(id); };
  }, [online, job]);

  /* Countdown; expiry auto-declines (backend cascades to next rider) */
  useEffect(() => {
    if (!offer) { offerIdRef.current = null; return; }
    if (offerIdRef.current !== offer.id) {
      offerIdRef.current = offer.id;
      if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    }
    setSecondsLeft(offerSecondsLeft(offer.expires_at, Date.now()));
    if (offerExpired(offer.expires_at, Date.now())) {
      setOffer(null);
      setMsg("Offer expired (25s) — auto-declined, passed to next rider.");
    }
  }, [offer, nowMs]);

  /* Location: high-accuracy watchPosition while online/job. Bad fixes
     (accuracy >1000m or outside Ghana — PD-EMGDF7 wrong/IP fix) are
     rejected with a visible reason, never posted. Manual pin fallback
     (labelled MANUAL) posts instead while set. Posts throttled to the
     15s heartbeat; fix must stay <=60s old for offers. */
  useEffect(() => {
    if (!online && !job) return;
    let stop = false;
    let lastPostAt = 0;
    const post = async (f: RiderFix) => {
      await api.postLocation(f.latitude, f.longitude, f.accuracyM);
      if (!stop) { setFix(f); setLastFixAt(f.at); setFixError(""); }
    };
    const maybePost = (f: RiderFix) => {
      const now = Date.now();
      if (now - lastPostAt < RIDER_RULES.heartbeatSeconds * 1000) {
        if (!stop) setFix(f); // pin/age display stays live between posts
        return;
      }
      lastPostAt = now;
      post(f).catch((e) => { if (!stop) setFixError(errMsg(e)); });
    };
    let wake: { release: () => Promise<void> } | null = null;
    (navigator as unknown as { wakeLock?: { request: (t: string) =>
      Promise<{ release: () => Promise<void> }> } }).wakeLock
      ?.request("screen").then((w) => { wake = w; }).catch(() => {});

    if (isMock) {
      const beat = () => maybePost({ latitude: 5.556, longitude: -0.182,
        accuracyM: 18, at: Date.now(), source: "SAMPLE" });
      beat();
      const id = setInterval(beat, RIDER_RULES.heartbeatSeconds * 1000);
      return () => { stop = true; clearInterval(id);
        wake?.release().catch(() => {}); };
    }
    if (isNativeApp() && nativeOptedIn) {
      // Background watcher (NativeRiderOptIn) feeds fixes through
      // handleNativeFix; only the manual-pin heartbeat runs here.
      const manualBeat = setInterval(() => {
        const pin = manualRef.current;
        if (pin) maybePost({ ...pin, accuracyM: null,
          at: Date.now(), source: "MANUAL" });
      }, 5000);
      return () => { stop = true; clearInterval(manualBeat);
        wake?.release().catch(() => {}); };
    }
    if (!navigator.geolocation) {
      setFixError("This device/browser has no GPS location — set your pin manually below.");
      return () => { stop = true; wake?.release().catch(() => {}); };
    }
    const watchId = navigator.geolocation.watchPosition(
      (pos) => {
        if (manualRef.current) return; // manual pin wins while set
        const candidate: RiderFix = {
          latitude: pos.coords.latitude, longitude: pos.coords.longitude,
          accuracyM: pos.coords.accuracy
            ? Math.round(pos.coords.accuracy) : null,
          at: Date.now(), source: "GPS",
        };
        const verdict = assessFix(candidate);
        if (!verdict.ok) {
          if (!stop) setFixError(verdict.reason ?? "GPS fix rejected.");
          return;
        }
        maybePost(candidate);
      },
      () => { if (!stop && !manualRef.current) setFixError(
        "Location permission off / no GPS fix — no offers until location is fresh (≤60s), or set your pin manually below."); },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 5000 },
    );
    // Manual-pin heartbeat: keep the manual fix fresh (<=60s) for offers.
    const manualBeat = setInterval(() => {
      const pin = manualRef.current;
      if (pin) maybePost({ ...pin, accuracyM: null,
        at: Date.now(), source: "MANUAL" });
    }, 5000);
    return () => { stop = true; clearInterval(manualBeat);
      navigator.geolocation.clearWatch(watchId);
      wake?.release().catch(() => {}); };
  }, [online, job, nativeOptedIn]);

  /* Native background-GPS fixes: same validation, throttle and
   * location endpoint as the web heartbeat. */
  const handleNativeFix = useCallback((nativeFix: NativeFix) => {
    if (manualRef.current) return; // manual pin wins while set
    const candidate: RiderFix = {
      latitude: nativeFix.latitude,
      longitude: nativeFix.longitude,
      accuracyM: nativeFix.accuracy !== null
        ? Math.round(nativeFix.accuracy) : null,
      at: Date.now(),
      source: "GPS",
    };
    const verdict = assessFix(candidate);
    if (!verdict.ok) {
      setFixError(verdict.reason ?? "GPS fix rejected.");
      return;
    }
    setFix(candidate);
    const now = Date.now();
    if (now - nativeLastPostRef.current < RIDER_RULES.heartbeatSeconds * 1000)
      return;
    nativeLastPostRef.current = now;
    api.postLocation(candidate.latitude, candidate.longitude,
      candidate.accuracyM)
      .then(() => { setLastFixAt(candidate.at); setFixError(""); })
      .catch((e) => setFixError(errMsg(e)));
  }, []);

  /* Poll while waiting for sender return instruction */
  useEffect(() => {
    if (job?.status !== "UNABLE_TO_DELIVER") return;
    const id = setInterval(() => { loadJob(job.task_id).catch(() => {}); }, 8000);
    return () => clearInterval(id);
  }, [job?.status, job?.task_id, loadJob]);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setMsg("");
    try { await fn(); }
    catch (e) { setMsgState(errMsg(e)); setMsgIsError(true); }
    finally { setBusy(false); }
  }

  const toggle = () => run(async () => {
    const r = await api.setAvailability(!online);
    setOnline(r.is_online);
    setMsg(r.is_online
      ? "Online. Keep this screen on; location posts every 15s, must stay ≤60s old for offers."
      : "You are offline.");
    if (!r.is_online) setOffer(null);
  });

  const respond = (accept: boolean) => run(async () => {
    if (!offer) return;
    try {
      const r = await api.respondToOffer(offer.id, accept);
      setOffer(null);
      if (accept) {
        localStorage.setItem(TASK_KEY, r.task_id);
        await loadJob(r.task_id);
        setMsg("Job accepted. Details revealed below — this view is logged.");
      } else setMsg("Offer declined — passed to the next rider.");
    } catch (e) {
      setOffer(null);
      setMsgState(e instanceof ApiError && e.code === "OFFER_EXPIRED"
        ? "Offer expired — passed to the next rider." : errMsg(e));
      setMsgIsError(true);
    }
  });

  const transition = async (fn: (taskId: string) => Promise<JobResponse>,
    doneMsg: string) => {
    if (!job) return;
    setBusy(true);
    try {
      const j = await fn(job.task_id);
      setJob(j);
      if (j.status === "ARRIVING_DROPOFF") setArrivedDropoffAt(Date.now());
      if (isTerminalJob(j.status)) {
        localStorage.removeItem(TASK_KEY);
        await loadEarnings();
      }
      setMsg(doneMsg);
    } catch (e) {
      setMsgState(errMsg(e)); setMsgIsError(true);
      throw e; // code forms parse attempts/lockout from the error
    } finally { setBusy(false); }
  };

  useEffect(() => { if (job) setTabState("active"); }, [job?.task_id]); // eslint-disable-line
  useEffect(() => { if (offer && !job) setTabState("offers"); }, [offer?.id]); // eslint-disable-line
  const stale = Boolean(online || job) && locationIsStale(lastFixAt, nowMs);
  const fixAge = locationAgeSeconds(lastFixAt, nowMs);
  const capLevel = earnings ? codCapLevel(
    earnings.cod_cash_outstanding_pesewas, earnings.cod_cash_cap_pesewas,
    earnings.cod_overdue_pesewas) : "ok";
  const summary = history ? summariseEarnings(history, new Date(nowMs)) : null;

  return (
    <main className="wrap">
      <h1>Rider</h1>
      {isMock && <div className="warn"><strong>SAMPLE simulation.</strong>{" "}
        Go online for a 25s offer. Pickup code <strong>2468</strong>, delivery
        PIN <strong>1357</strong>, COD cash Osu → Labadi. No real SMS/payments.</div>}

      <nav className="row tabbar" aria-label="Rider sections" role="tablist">
        {RIDER_TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id}
          className={`tabbtn ${tab === t.id ? "active" : ""}`}
          onClick={() => setTab(t.id)}>{t.label}
          {t.id === "offers" && offer ? " ●" : ""}</button>)}
      </nav>
      {msg && <p ref={msgRef} className={msgIsError ? "err" : "hint"}
        role={msgIsError ? "alert" : "status"}>{msg}</p>}
      <section className="card rider-next" aria-live="polite">
        <span className="hint">Your next action</span>
        <strong>{riderNextAction({ online, hasOffer: Boolean(offer),
          jobStatus: job?.status ?? null,
          approved: profile?.status === "APPROVED",
          hasVehicle: vehicles.some((v) => v.is_active), stale })}</strong>
      </section>
      {tab === "dashboard" && <>
      <div className="grid three">
        <KpiCard label="Status" value={online ? "Online" : "Offline"}
          hint={profile ? profile.status : "Profile loading"} />
        <KpiCard label="Earnings owed" value={earnings ? ghs(earnings.earnings_owed_pesewas) : "—"}
          hint={summary ? `Today ${ghs(summary.todayPesewas)}` : undefined} />
        <KpiCard label="COD to remit" value={earnings ? ghs(earnings.cod_cash_outstanding_pesewas) : "—"}
          hint={earnings ? `${earnings.completed_deliveries} completed` : undefined} />
      </div>
      {!profile && !noProfile && <Skeleton lines={2} />}
      {isNativeApp() ? (
        <NativeRiderOptIn
          active={Boolean(online || job)}
          optedIn={nativeOptedIn}
          onOptedInChange={setNativeOptedIn}
          onFix={handleNativeFix}
        />
      ) : (
        <PushOptIn audience="rider" />
      )}
      </>}
      {(tab === "dashboard" || tab === "offers" || tab === "active") && (
      <section className="card">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div>
            <strong>{online
              ? (vehicles.some((v) => v.is_active)
                  ? "Online — receiving offers"
                  : "Online — NOT receiving offers")
              : "Offline"}</strong>
            <div className="hint">
              {profile ? `${profile.first_name} ${profile.last_name} · ${profile.status}${formatRatingAggregate(profile.rating_average, profile.rating_count) ? ` · ${formatRatingAggregate(profile.rating_average, profile.rating_count)}` : ""}`
                : "Rider profile loading…"}
              {profile && profile.status !== "APPROVED" &&
                " — dispatch needs APPROVED + active vehicle + fresh location."}
            </div>
            <div className="hint">Location every {RIDER_RULES.heartbeatSeconds}s
              {fixAge != null ? ` · last fix ${fixAge}s ago` : " · no fix yet"}
              {isMock ? " (SAMPLE)" : ""}. Keep the app open with the screen on while you are online.</div>
          </div>
          <button className={`toggle ${online ? "on" : ""}`} onClick={toggle}
            disabled={busy || Boolean(job)}
            aria-label={online ? "Go offline" : "Go online"} aria-pressed={online} />
        </div>
        {online && !vehicles.some((v) => v.is_active) &&
          <div className="warn" role="alert">
            <strong>No active vehicle.</strong> Dispatch only offers work to
            riders with an active vehicle — add one below, or offers will
            never arrive however long you stay online.</div>}
        {stale && <div className="warn" role="alert">
          <strong>Location stale{fixAge != null ? ` (${fixAge}s)` : ""}.</strong>{" "}
          Offers need a fix ≤60s old. Check GPS/permission, keep screen on.</div>}
        {fixError && <p className="err" role="alert">{fixError}</p>}
        {(online || job) && (
          <RiderLocationPanel fix={fix} fixAge={fixAge} stale={stale}
            manualPin={manualPin}
            onManualPin={async (pin) => {
              setManualPin(pin);
              if (pin) {
                const f: RiderFix = { ...pin, accuracyM: null,
                  at: Date.now(), source: "MANUAL" };
                try {
                  await api.postLocation(pin.latitude, pin.longitude, null);
                  setFix(f); setLastFixAt(f.at); setFixError("");
                  setMsg("Manual pin set (labelled MANUAL) — offers use this position until you clear it.");
                } catch (e) { setFixError(errMsg(e)); }
              } else setMsg("Manual pin cleared — back to GPS.");
            }} />)}
      </section>)}
      {(tab === "offers" || tab === "dashboard") && !offer && !job && (
        <EmptyState title={online ? "No offer right now" : "You are offline"}>
          {online ? "Sequential offers arrive here with a 25-second countdown."
            : "Go online on the dashboard to receive offers."}</EmptyState>)}
      {(tab === "offers" || tab === "dashboard") && offer && secondsLeft > 0 && !job && (
        <section className="card" aria-live="assertive">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>New delivery offer</h2><span className="countdown">{secondsLeft}s</span>
          </div>
          <p className="hint">Sequential offer, ring {(offer.ring_m / 1000).toFixed(0)} km.
            Areas/money only — address & phone reveal after accept (logged).</p>
          <table><tbody>
            <tr><td>Pickup</td><td>{offer.pickup_area ?? "—"}
              {offer.distance_to_pickup_m != null &&
                ` (${(offer.distance_to_pickup_m / 1000).toFixed(1)} km away)`}</td></tr>
            <tr><td>Dropoff</td><td>{offer.dropoff_area ?? "—"}</td></tr>
            <tr><td>Trip</td><td>{offer.trip_distance_m != null
              ? `${(offer.trip_distance_m / 1000).toFixed(1)} km` : "—"}</td></tr>
            <tr><td>You earn</td><td>{offer.rider_earnings_estimate_pesewas != null
              ? ghs(offer.rider_earnings_estimate_pesewas) : "—"}</td></tr>
            <tr><td>COD goods at door</td><td>{offer.cod_amount_pesewas
              ? ghs(offer.cod_amount_pesewas) : "Nothing"}</td></tr>
          </tbody></table>
          <div className="row">
            <button className="btn rider-big" disabled={busy} onClick={() => respond(true)}>Accept delivery</button>
            <button className="btn danger rider-big" disabled={busy} onClick={() => respond(false)}>Decline</button>
          </div>
        </section>
      )}
      {online && !offer && !job && tab !== "offers" && tab !== "dashboard" &&
        <p className="hint">Waiting for offers (rings 2/4/7 km, 10-min search)…</p>}

      {(tab === "active" || tab === "dashboard") && job && <JobFlow job={job} busy={busy} arrivedDropoffAt={arrivedDropoffAt}
        nowMs={nowMs} transition={transition} run={run}
        onDone={() => { setJob(null); setArrivedDropoffAt(null); }} />}

      {(tab === "earnings" || tab === "dashboard") && (
      <section className="card">
        <h2>Earnings & COD cash</h2>
        {earnings ? <>
          <div className="grid three">
            <div><div className="hint">Earnings owed</div>
              <strong>{ghs(earnings.earnings_owed_pesewas)}</strong>
              <div className="hint">Fee cash in hand {ghs(earnings.fee_cash_held_pesewas)}</div></div>
            <div><div className="hint">COD cash to remit</div>
              <strong>{ghs(earnings.cod_cash_outstanding_pesewas)}</strong>
              <div className="hint">Cap {ghs(earnings.cod_cash_cap_pesewas)} ·
                max/order {ghs(earnings.cod_max_per_order_pesewas)}
                {earnings.cod_on_probation ? " · probation" : ""}</div></div>
            <div><div className="hint">Completed</div>
              <strong>{earnings.completed_deliveries}</strong>
              <div className="hint">Remit same day by 22:00 (4h once cap hit).</div></div>
          </div>
          <div className="capbar"><div style={{ width:
            `${codCapPercent(earnings.cod_cash_outstanding_pesewas, earnings.cod_cash_cap_pesewas)}%` }} /></div>
          {capLevel === "near" && <div className="warn">Near COD cap — remit soon or cash-COD offers stop.</div>}
          {capLevel === "at-cap" && <div className="warn" role="alert"><strong>At COD cash cap.</strong> Remit now; new cash-COD work blocked.</div>}
          {capLevel === "overdue" && <div className="warn" role="alert"><strong>{ghs(earnings.cod_overdue_pesewas)} remittance overdue.</strong> Remit immediately; cash-COD blocked.</div>}
          <RemitForm outstanding={earnings.cod_cash_outstanding_pesewas}
            busy={busy} run={run} setMsg={setMsg} onDone={loadEarnings} />
        </> : <p className="hint">Earnings load once your rider profile exists.</p>}
        {summary && history ? <>
          <h3>Today / this week {isMock && "(SAMPLE)"}</h3>
          <table><tbody>
            <tr><td>Today</td><td>{ghs(summary.todayPesewas)} · {summary.todayJobs} job(s)</td></tr>
            <tr><td>This week</td><td>{ghs(summary.weekPesewas)} · {summary.weekJobs} job(s)</td></tr>
          </tbody></table>
          <table><thead><tr><th>Job</th><th>When</th><th>Earned</th><th>COD</th></tr></thead>
            <tbody>{history.slice(0, 8).map((h) => (
              <tr key={h.taskId}><td>{h.reference}</td>
                <td>{new Date(h.completedAt).toLocaleString()}</td>
                <td>{ghs(h.earningsPesewas)}</td><td>{ghs(h.codCollectedPesewas)}</td></tr>
            ))}</tbody></table>
        </> : !isMock && <p className="hint">Today, this week and per-job history are coming soon.
          Your totals above are always up to date.</p>}
      </section>)}
      {(tab === "profile" || tab === "dashboard") && (
      <Onboarding profile={profile} noProfile={noProfile} vehicles={vehicles}
        documents={documents} busy={busy} run={run} setMsg={setMsg}
        refresh={async () => {
          setProfile(await api.getRiderProfile().catch(() => profile));
          setNoProfile(false);
          setVehicles(await api.listVehicles().catch(() => vehicles));
          setDocuments(await api.listDocuments().catch(() => documents));
        }} />)}
    </main>
  );
}


function RiderLocationPanel(props: {
  fix: RiderFix | null; fixAge: number | null; stale: boolean;
  manualPin: LatLng | null;
  onManualPin: (pin: LatLng | null) => Promise<void>;
}) {
  const { fix, manualPin } = props;
  const shown = manualPin ?? fix;
  const area = shown ? nearestPresetArea(shown) : null;
  return (
    <div>
      <h3>Your location {fix?.source === "MANUAL" || manualPin
        ? <span className="pill amber">MANUAL pin</span>
        : fix ? <span className="pill">GPS</span> : null}</h3>
      <Suspense fallback={<div className="map-fallback">Loading map…</div>}>
        <MapView rider={shown} riderStale={props.stale}
          riderAccuracyM={manualPin ? null : fix?.accuracyM}
          onRiderPinChange={manualPin
            ? (pin) => { void props.onManualPin(pin); } : undefined}
          showZone heightPx={240}
          ariaLabel="Map with your rider pin" />
      </Suspense>
      <p className="hint" aria-live="polite">
        {shown
          ? <>Pin {formatCoords(shown)}
              {area && <> · near {area.area} ({formatDistanceKm(area.distanceM)})</>}
              {fix?.accuracyM != null && !manualPin &&
                <> · accuracy ±{fix.accuracyM} m</>}
              {props.fixAge != null && <> · last fix {props.fixAge}s ago</>}
              {props.stale && <> · <strong>stale — offers paused</strong></>}</>
          : "No location fix yet — allow precise location, or set a manual pin."}
      </p>
      {manualPin ? <>
        <p className="hint">Tap/drag the R pin to where you actually are.
          Manual position is labelled MANUAL and kept fresh while online.</p>
        <div className="row">
          <button type="button" className="btn ghost"
            onClick={() => void props.onManualPin(null)}>
            Clear manual pin — use GPS</button>
        </div>
      </> : <>
        <p className="hint">GPS wrong or too vague? Set your pin manually
          (pilot fallback — labelled MANUAL):</p>
        <div className="row">
          {PRESET_PLACES.map((place) => (
            <button type="button" key={place.area} className="btn ghost"
              onClick={() => void props.onManualPin(
                { latitude: place.latitude, longitude: place.longitude })}>
              I'm in {place.area}</button>))}
        </div>
      </>}
    </div>
  );
}

type Transition = (fn: (taskId: string) => Promise<JobResponse>,
  msg: string) => Promise<void>;
type Run = (fn: () => Promise<void>) => Promise<void>;

function JobFlow(props: {
  job: JobResponse; busy: boolean; arrivedDropoffAt: number | null;
  nowMs: number; transition: Transition; run: Run; onDone: () => void;
}) {
  const { job, busy } = props;
  const action = nextRiderAction(job.status);
  const step = jobStepIndex(job.status);
  const dest = ["ASSIGNED", "ARRIVING_PICKUP", "RETURNING"].includes(job.status)
    ? job.sender : job.recipient;
  const waited = props.arrivedDropoffAt
    ? Math.floor((props.nowMs - props.arrivedDropoffAt) / 1000) : null;
  return (
    <section className="card" aria-live="polite">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2>Current job {job.reference}</h2>
        <StatusBadge status={job.status} />
      </div>
      <div className="steps">
        {JOB_STEPS.map((s, i) => (
          <span key={s.status} className={`step ${i <= step ? "on" : ""}`}>{s.label}</span>))}
        {step < 0 && <span className="step on">Unable / return</span>}
      </div>
      <p className="hint">{job.package_description} · {job.package_category} ·{" "}
        {job.package_weight_kg} kg · {job.package_size_band}
        {job.package_fragile ? " · FRAGILE" : ""}
        {job.leave_at_door ? ` · Leave at door: ${job.leave_at_door_instruction ?? ""}` : ""}</p>
      <div className="grid two">
        <PartyCard title="Pickup — sender" party={job.sender} />
        <PartyCard title="Dropoff — recipient" party={job.recipient} />
      </div>
      <p className="hint">Phones revealed after assignment only; every job view
        is logged (D7). Do not share them.</p>
      <div className="row">
        <a className="btn" target="_blank" rel="noreferrer"
          href={googleMapsDirectionsUrl(dest)}>Navigate — Google Maps</a>
        <a className="btn ghost" target="_blank" rel="noreferrer"
          href={osmDirectionsUrl(dest)}>OpenStreetMap directions</a>
      </div>
      <table><tbody>
        <tr><td>Delivery fee</td><td>{ghs(job.delivery_fee_pesewas)}</td></tr>
        <tr><td>COD goods</td><td>{ghs(job.cod_amount_pesewas)}</td></tr>
        <tr><td>COD cash fee</td><td>{ghs(job.cod_fee_pesewas)}</td></tr>
        <tr className="total"><td>Collect at door ({job.payment_method.replaceAll("_", " ")})</td>
          <td>{job.total_collectable_pesewas ? ghs(job.total_collectable_pesewas) : "Nothing"}</td></tr>
      </tbody></table>

      {action === "arrive-pickup" && (
        <button className="btn block rider-big" disabled={busy} onClick={() =>
          props.transition((id) => api.arrivePickup(id),
            "Arriving at pickup. Ask sender for pickup code.")}>Arriving pickup</button>)}
      {action === "confirm-pickup" && (
        <CodeForm label="Sender pickup code (4 digits)" busy={busy}
          hint={isMock ? "SAMPLE pickup code: 2468" : undefined}
          onSubmit={(code) => props.transition(
            (id) => api.confirmPickup(id, code), "Pickup confirmed. Depart when ready.")} />)}
      {action === "depart" && (
        <button className="btn block rider-big" disabled={busy} onClick={() =>
          props.transition((id) => api.depart(id), "En route to dropoff.")}>
          Depart — en route</button>)}
      {action === "arrive-dropoff" && (
        <button className="btn block rider-big" disabled={busy} onClick={() =>
          props.transition((id) => api.arriveDropoff(id),
            "Arriving dropoff. Recipient told to have PIN ready.")}>Arriving dropoff</button>)}
      {action === "complete" && (
        <CompleteForm job={job} busy={busy} waited={waited}
          run={props.run} transition={props.transition} />)}
      {action === "wait-return-instruction" && (
        <div className="warn">Unable to deliver recorded. Waiting for sender to
          instruct return (only sender/system can start it). Keep package safe;
          this screen refreshes automatically.</div>)}
      {action === "return-complete" && <>
        <p>Return package to sender, then enter sender pickup code.</p>
        <CodeForm label="Return code — sender pickup code" busy={busy}
          hint={isMock ? "SAMPLE pickup code: 2468" : undefined}
          onSubmit={(code) => props.transition(
            (id) => api.returnComplete(id, code), "Return complete. Thank you.")} />
      </>}
      {isTerminalJob(job.status) && (
        <div className="ok">
          <strong>{job.status === "DELIVERED" ? "Delivered" : "Returned"}</strong>
          {job.proof_type ? ` · proof ${job.proof_type.replaceAll("_", " ")}` : ""}
          {job.proof_type === "WITHOUT_PIN" && " — flagged for ops review."}
          {job.status === "DELIVERED" && job.cod_amount_pesewas > 0 &&
            ` Remit ${ghs(job.cod_amount_pesewas)} COD goods cash by 22:00 today.`}
          <div className="row" style={{ marginTop: ".6rem" }}>
            <button className="btn" onClick={props.onDone}>Back to offers</button>
          </div>
        </div>)}
    </section>
  );
}

function PartyCard({ title, party }: { title: string; party: JobResponse["sender"] }) {
  return (
    <section className="card" style={{ margin: 0 }}>
      <h3>{title}</h3>
      <p><strong>{party.name}</strong><br />
        {party.address_text}, {party.area}, {party.city}
        {party.landmark ? <><br />Landmark: {party.landmark}</> : null}
        {party.ghana_post_gps ? <><br />GhanaPost GPS: {party.ghana_post_gps}</> : null}</p>
      <a className="btn ghost" href={`tel:${party.phone_e164}`}>Call {party.phone_e164}</a>
    </section>
  );
}

function CodeForm({ label, hint, busy, onSubmit }: {
  label: string; hint?: string; busy: boolean;
  onSubmit: (code: string) => Promise<void>;
}) {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [attempts, setAttempts] =
    useState<ReturnType<typeof parseCodeAttempt> | null>(null);
  return (
    <form onSubmit={async (e) => {
      e.preventDefault();
      if (!isFourDigitCode(code)) { setError("Enter the 4-digit code."); return; }
      setError("");
      try { await onSubmit(code.trim()); }
      catch (err) {
        setAttempts(parseCodeAttempt(
          err instanceof ApiError ? err.code : null, errMsg(err)));
        setError(errMsg(err));
      }
    }}>
      <label>{label}
        <input inputMode="numeric" maxLength={4} value={code}
          disabled={attempts?.locked}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></label>
      {hint && <p className="hint">{hint}</p>}
      {attempts && !attempts.locked && attempts.attemptsLeft != null &&
        <p className="err">{attempts.attemptsLeft} attempt(s) left before lockout.</p>}
      {attempts?.locked && <div className="warn" role="alert">
        <strong>Code locked</strong> after {RIDER_RULES.codeMaxAttempts} wrong
        attempts. Contact support/ops to unlock.</div>}
      {error && !attempts?.locked && <p className="err" role="alert">{error}</p>}
      <button className="btn block rider-big" disabled={busy || attempts?.locked}>Verify code</button>
    </form>
  );
}

function CompleteForm(props: {
  job: JobResponse; busy: boolean; waited: number | null;
  run: Run; transition: Transition;
}) {
  const { job, busy } = props;
  const [pin, setPin] = useState("");
  const [withoutPin, setWithoutPin] = useState(false);
  const [reason, setReason] = useState("");
  const [photoKey, setPhotoKey] = useState<string | null>(null);
  const [photoName, setPhotoName] = useState("");
  const [collected, setCollected] =
    useState((job.total_collectable_pesewas / 100).toFixed(2));
  const [method, setMethod] = useState<"CASH" | "MOMO">(
    job.payment_method === "COD_MOMO" ? "MOMO" : "CASH");
  const [reference, setReference] = useState("");
  const [error, setError] = useState("");
  const [attempts, setAttempts] =
    useState<ReturnType<typeof parseCodeAttempt> | null>(null);
  const [unableReason, setUnableReason] = useState("");
  const [contactAttempts, setContactAttempts] = useState(1);
  const isCod = job.payment_method.startsWith("COD")
    && job.total_collectable_pesewas > 0;
  const [codMomo, setCodMomo] = useState<CodMomoCheckoutResponse | null>(null);
  const [qrUrl, setQrUrl] = useState("");
  const [samplePaid, setSamplePaid] = useState(false);
  const codSettled = samplePaid || codMomo?.settled
    || job.cod_collection_status === "SETTLED_DIRECT";
  useEffect(() => {
    if (job.payment_method !== "COD_MOMO") return;
    let live = true;
    const load = () => api.codMomoCheckout(job.task_id)
      .then((r) => { if (live) setCodMomo(r); }).catch(() => null);
    load();
    const t = setInterval(load, 5000);
    return () => { live = false; clearInterval(t); };
  }, [job.payment_method, job.task_id]);
  useEffect(() => {
    if (codMomo?.checkout_url)
      QRCode.toDataURL(codMomo.checkout_url, { width: 220 })
        .then(setQrUrl).catch(() => setQrUrl(""));
  }, [codMomo?.checkout_url]);
  const waitLeft = props.waited == null ? null
    : Math.max(0, RIDER_RULES.waitFreeMinutes * 60 - props.waited);

  const submit = () => props.run(async () => {
    setError("");
    if (!withoutPin && !isFourDigitCode(pin)) {
      setError("Enter recipient 4-digit PIN."); return;
    }
    if (withoutPin) {
      const v = validateWithoutPin({ reason, proofPhotoKey: photoKey });
      if (v) { setError(v); return; }
    }
    if (job.payment_method === "COD_MOMO" && !codSettled) {
      setError("COD-MoMo not confirmed yet — keep the parcel until Bachs confirms payment.");
      return;
    }
    const collectedPesewas = isCod ? pesewasFromGhs(collected) : null;
    if (isCod && collectedPesewas !== job.total_collectable_pesewas) {
      setError(`Collect exactly ${ghs(job.total_collectable_pesewas)} — backend rejects other amounts.`);
      return;
    }
    try {
      await props.transition((id) => api.completeDelivery(id, {
        pin: withoutPin ? null : pin.trim(),
        without_pin_reason: withoutPin ? reason.trim() : null,
        proof_photo_key: withoutPin ? photoKey : null,
        cod_collected_pesewas: collectedPesewas,
        cod_collection_method: isCod ? method : null,
        cod_reference: reference.trim() || null,
      }), withoutPin ? "Delivered WITHOUT PIN — flagged for review."
        : "Delivered. PIN confirmed.");
    } catch (err) {
      setAttempts(parseCodeAttempt(
        err instanceof ApiError ? err.code : null, errMsg(err)));
      setError(errMsg(err));
      throw err;
    }
  });

  return (
    <div>
      {isCod && <>
        <h3>Collect at the door</h3>
        <p>Collect exactly <strong>{ghs(job.total_collectable_pesewas)}</strong>{" "}
          ({ghs(job.cod_amount_pesewas)} goods + {ghs(job.delivery_fee_pesewas)} fee
          {job.cod_fee_pesewas ? ` + ${ghs(job.cod_fee_pesewas)} COD fee` : ""})
          before completing. Cash COD ≤ GH₵500/order; remit goods cash by 22:00.</p>
        {job.payment_method === "COD_MOMO" && (
          <div className={codSettled ? "ok" : "warn"}>
            <strong>{codSettled ? "MoMo paid — confirmed" : "Waiting for MoMo payment"}</strong>
            <p>Recipient scans QR or opens link and pays exactly {ghs(codMomo?.amount_pesewas ?? job.total_collectable_pesewas)}.
              Bachs 3.5% fee {codMomo ? ghs(codMomo.estimated_bachs_fee_pesewas) : ""} is deducted from the sender payout, not added here.
              Do not release the parcel on "I have paid" — wait for confirmed.</p>
            {qrUrl && <img src={qrUrl} alt="COD MoMo payment QR code" width={220} height={220} />}
            {codMomo?.checkout_url && <p><a href={codMomo.checkout_url} target="_blank" rel="noreferrer">Open payment link</a>{" "}
              <button type="button" className="btn ghost" onClick={() =>
                navigator.clipboard?.writeText(codMomo.checkout_url ?? "")}>Copy link</button></p>}
            {isMock && !codSettled && <button type="button" className="btn ghost"
              onClick={() => setSamplePaid(true)}>SAMPLE: simulate payment confirmed</button>}
          </div>)}
        <label>Amount collected (GH₵)<input inputMode="decimal" value={collected}
          onChange={(e) => setCollected(e.target.value)} /></label>
        <label>Method<select value={method}
          onChange={(e) => setMethod(e.target.value as "CASH" | "MOMO")}>
          <option value="CASH">Cash</option><option value="MOMO">MoMo</option>
        </select></label>
        {method === "MOMO" && <label>MoMo reference<input value={reference}
          onChange={(e) => setReference(e.target.value)} /></label>}
      </>}
      <label className="check">
        <input type="checkbox" checked={withoutPin}
          onChange={(e) => setWithoutPin(e.target.checked)} />
        <span>No PIN — exception only: photo + reason, flagged for review</span>
      </label>
      {!withoutPin ? <>
        <label>Recipient delivery PIN<input inputMode="numeric" maxLength={4}
          value={pin} disabled={attempts?.locked}
          onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))} /></label>
        {isMock && <p className="hint">SAMPLE delivery PIN: 1357</p>}
      </> : <>
        <label>Reason for no PIN<textarea value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="e.g. Recipient phone dead; ID checked at door" /></label>
        <label>Proof photo<input type="file" accept="image/*"
          capture="environment" onChange={async (e) => {
            const f = e.target.files?.[0];
            if (!f) return;
            setPhotoName(f.name); setError("");
            try { setPhotoKey(await api.uploadProofPhoto(f)); }
            catch (err) { setPhotoKey(null); setError(errMsg(err)); }
          }} /></label>
        {photoKey && <p className="hint">Photo ready{isMock ? " (SAMPLE key)" : ""}: {photoName}</p>}
        {!isMock && <label>Storage key (ops upload — upload endpoint not built yet)
          <input value={photoKey ?? ""} placeholder="proof/…"
            onChange={(e) => setPhotoKey(e.target.value.trim() || null)} /></label>}
        <div className="warn">Flagged WITHOUT_PIN and reviewed by ops. Never skip PIN casually.</div>
      </>}
      {attempts && !attempts.locked && attempts.attemptsLeft != null &&
        <p className="err">{attempts.attemptsLeft} PIN attempt(s) left before lockout.</p>}
      {attempts?.locked && <div className="warn" role="alert">
        <strong>PIN locked</strong> after {RIDER_RULES.codeMaxAttempts} attempts.
        Contact support/ops, or use flagged without-PIN only if genuine.</div>}
      {error && <p className="err" role="alert">{error}</p>}
      <button className="btn block rider-big" disabled={busy || (attempts?.locked && !withoutPin)
        || (job.payment_method === "COD_MOMO" && !codSettled)}
        onClick={submit}>
        {withoutPin ? "Complete without PIN (flagged)" : "Verify PIN & complete"}</button>

      <hr /><h3>Unable to deliver</h3>
      <p className="hint">Wait {RIDER_RULES.waitFreeMinutes} min + log contact attempt.
        {waitLeft != null && waitLeft > 0
          ? ` Timer ${Math.floor(waitLeft / 60)}:${String(waitLeft % 60).padStart(2, "0")} left.`
          : " Wait complete."}
        {isMock ? " SAMPLE wait fast-forwarded." : ""}</p>
      <label>Reason<textarea value={unableReason}
        onChange={(e) => setUnableReason(e.target.value)}
        placeholder="e.g. Recipient not answering, gate locked" /></label>
      <label>Contact attempts<input type="number" min={0} max={50}
        value={contactAttempts}
        onChange={(e) => setContactAttempts(Number(e.target.value))} /></label>
      <button className="btn danger block" disabled={busy} onClick={() => {
        const v = validateUnableToDeliver({
          reason: unableReason, contactAttempts,
          waitedSeconds: isMock ? RIDER_RULES.waitFreeMinutes * 60 : props.waited,
        });
        if (v) { setError(v); return; }
        props.transition((id) => api.unableToDeliver(
          id, unableReason.trim(), contactAttempts),
          "Unable recorded. Sender asked: return / leave-at-door / redeliver.");
      }}>Unable to deliver</button>
    </div>
  );
}

function RemitForm({ outstanding, busy, run, setMsg, onDone }: {
  outstanding: number; busy: boolean; run: Run;
  setMsg: (m: string) => void; onDone: () => Promise<void>;
}) {
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState<"MOMO" | "CASH">("MOMO");
  const [reference, setReference] = useState("");
  if (outstanding <= 0) return <p className="hint">No COD cash outstanding.</p>;
  return (
    <form onSubmit={(e) => {
      e.preventDefault();
      const pesewas = pesewasFromGhs(amount);
      if (!pesewas) { setMsg("Enter a remittance amount."); return; }
      run(async () => {
        const r = await api.recordRemittance(pesewas, method,
          reference.trim() || null);
        setMsg(`Remittance recorded. Outstanding ${ghs(r.outstanding_after_pesewas)}.`);
        setAmount(""); setReference("");
        await onDone();
      });
    }}>
      <h3>Record COD remittance</h3>
      <div className="grid three">
        <label>Amount (GH₵)<input inputMode="decimal" value={amount}
          placeholder={(outstanding / 100).toFixed(2)}
          onChange={(e) => setAmount(e.target.value)} /></label>
        <label>Method<select value={method}
          onChange={(e) => setMethod(e.target.value as "MOMO" | "CASH")}>
          <option value="MOMO">MoMo</option><option value="CASH">Cash to ops</option>
        </select></label>
        <label>Reference<input value={reference}
          onChange={(e) => setReference(e.target.value)} /></label>
      </div>
      <button className="btn" disabled={busy}>Record remittance</button>
      <span className="hint"> Same day by 22:00; 4h once cap hit.</span>
    </form>
  );
}

function Onboarding(props: {
  profile: RiderProfileResponse | null; noProfile: boolean;
  vehicles: RiderVehicleResponse[]; documents: RiderDocumentResponse[];
  busy: boolean; run: Run; setMsg: (m: string) => void;
  refresh: () => Promise<void>;
}) {
  const [form, setForm] = useState({ first_name: "", last_name: "",
    date_of_birth: "", emergency_contact_name: "", emergency_contact_phone: "" });
  const [vehicle, setVehicle] = useState({
    vehicle_type: "MOTORCYCLE" as RiderVehicleResponse["vehicle_type"],
    make: "", model: "", colour: "", registration_number: "" });
  const [docType, setDocType] = useState<RiderDocumentType>("GOVERNMENT_ID");
  const [docFile, setDocFile] = useState<File | null>(null);
  const [docMsg, setDocMsg] = useState("");
  const [docError, setDocError] = useState("");
  const [uploading, setUploading] = useState(false);
  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }));
  return (
    <section className="card">
      <h2>Onboarding & status</h2>
      {props.profile ? (
        <p>Status <span className="pill">{props.profile.status}</span>
          {props.profile.rejection_reason && <> {props.profile.rejection_reason}</>}
          <span className="hint"> Dispatch: APPROVED + active vehicle + fresh
            location + COD within cap.</span></p>
      ) : props.noProfile ? (
        <form onSubmit={(e) => {
          e.preventDefault();
          props.run(async () => {
            await api.applyAsRider(form);
            props.setMsg("Application submitted — PENDING ops approval.");
            await props.refresh();
          });
        }}>
          <p className="hint">Apply to ride (18+), then vehicle + documents.</p>
          <div className="grid two">
            <label>First name<input required value={form.first_name}
              onChange={(e) => set("first_name", e.target.value)} /></label>
            <label>Last name<input required value={form.last_name}
              onChange={(e) => set("last_name", e.target.value)} /></label>
            <label>Date of birth<input required type="date" value={form.date_of_birth}
              onChange={(e) => set("date_of_birth", e.target.value)} /></label>
            <label>Emergency contact<input required value={form.emergency_contact_name}
              onChange={(e) => set("emergency_contact_name", e.target.value)} /></label>
            <label>Emergency phone<input required value={form.emergency_contact_phone}
              onChange={(e) => set("emergency_contact_phone", e.target.value)} /></label>
          </div>
          <button className="btn" disabled={props.busy}>Submit application</button>
        </form>
      ) : <p className="hint">Loading profile… sign in first if this persists.</p>}

      <h3>Vehicle</h3>
      {props.vehicles.length ? (
        <table><tbody>{props.vehicles.map((v) => (
          <tr key={v.id}><td>{v.vehicle_type} {v.make} {v.model} ({v.colour})</td>
            <td>{v.registration_number}{v.is_active ? "" : " · inactive"}</td></tr>
        ))}</tbody></table>
      ) : <p className="hint">No vehicle — dispatch requires an active vehicle.</p>}
      <form onSubmit={(e) => {
        e.preventDefault();
        props.run(async () => {
          await api.addVehicle(vehicle);
          props.setMsg("Vehicle added."); await props.refresh();
        });
      }}>
        <div className="grid two">
          <label>Type<select value={vehicle.vehicle_type} onChange={(e) =>
            setVehicle((v) => ({ ...v,
              vehicle_type: e.target.value as typeof v.vehicle_type }))}>
            <option>MOTORCYCLE</option><option>CAR</option>
            <option>VAN</option><option>BICYCLE</option></select></label>
          <label>Make<input required value={vehicle.make} onChange={(e) =>
            setVehicle((v) => ({ ...v, make: e.target.value }))} /></label>
          <label>Model<input required value={vehicle.model} onChange={(e) =>
            setVehicle((v) => ({ ...v, model: e.target.value }))} /></label>
          <label>Colour<input required value={vehicle.colour} onChange={(e) =>
            setVehicle((v) => ({ ...v, colour: e.target.value }))} /></label>
          <label>Registration<input required value={vehicle.registration_number}
            onChange={(e) => setVehicle((v) => ({ ...v,
              registration_number: e.target.value }))} /></label>
        </div>
        <button className="btn ghost" disabled={props.busy}>Add vehicle</button>
      </form>

      <h3>Documents</h3>
      {props.documents.length ? (
        <table><tbody>{props.documents.map((d) => (
          <tr key={d.id}><td>{d.document_type.replaceAll("_", " ")} · {d.original_filename}</td>
            <td>{d.status}{d.review_note ? ` — ${d.review_note}` : ""}</td></tr>
        ))}</tbody></table>
      ) : <p className="hint">No documents. Ghana Card + licence for approval.</p>}
      <form onSubmit={(e) => {
        e.preventDefault();
        setDocMsg(""); setDocError(""); setUploading(true);
        props.run(async () => {
          try {
            if (!docFile) throw new Error("Choose a photo or PDF of the document first.");
            const key = await api.uploadRiderDocument(docFile);
            await api.submitDocument({
              document_type: docType, storage_key: key,
              original_filename: docFile.name,
              mime_type: inferUploadMimeType(docFile),
              expires_on: null });
          } catch (err) {
            // Inline, next to the button the rider just tapped — the
            // global banner alone was invisible from this form.
            setDocError(errMsg(err));
            return; // inline only: global banner would scroll away from here
          }
          setDocFile(null);
          setDocMsg("Document uploaded and submitted for review — see it in the list above (PENDING).");
          await props.refresh();
        }).finally(() => setUploading(false));
      }}>
        <div className="grid two">
          <label>Type<select value={docType}
            onChange={(e) => setDocType(e.target.value as RiderDocumentType)}>
            <option value="GOVERNMENT_ID">Ghana Card</option>
            <option value="DRIVERS_LICENCE">Driver's licence</option>
            <option value="VEHICLE_REGISTRATION">Vehicle registration</option>
            <option value="VEHICLE_INSURANCE">Vehicle insurance</option>
            <option value="PROFILE_PHOTO">Profile photo</option>
          </select></label>
          <label>Photo / PDF<input type="file" required
            accept="image/jpeg,image/png,image/webp,application/pdf"
            onChange={(e) => { setDocFile(e.target.files?.[0] ?? null);
              setDocMsg(""); setDocError(""); }} /></label>
        </div>
        <p className="hint">{isMock
          ? "SAMPLE upload in mock mode — no file leaves this device."
          : "Uploads privately for ops review (JPEG, PNG, WebP or PDF)."}</p>
        {docError && <p className="err" role="alert">{docError}</p>}
        {docMsg && <p className="hint" role="status">{docMsg}</p>}
        <button className="btn ghost" disabled={props.busy || uploading}>
          {uploading ? "Uploading…" : "Submit document"}</button>
      </form>
    </section>
  );
}
