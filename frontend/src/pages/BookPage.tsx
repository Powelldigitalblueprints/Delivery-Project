import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, API_MODE, ApiError, type CourierOrderResponse, type CourierQuoteCreate, type CourierQuoteResponse, type PaymentConfigResponse } from "../api";
import { checkZone, PILOT_ZONE_NAME, PRESET_PLACES } from "../lib/geofence";
import { ghs, quoteBreakdown, type PaymentMethod } from "../lib/pricing";
import { bookingErrorStep, normalizeGhanaPhone, parseGhsAmount, sameLocationWarning, validateBooking, validateDetailsStep, type BookingDraft } from "../lib/validation";
import { savePendingPayment } from "../lib/paymentReturn";
import PinDropPanel from "../components/PinDropPanel";
import AddressSearch from "../components/AddressSearch";
import SavedPlaces from "../components/SavedPlaces";
import type { AddressSuggestion, SavedPlace } from "../lib/places";
import type { PinId } from "../components/map/MapView";
import { distanceSourceLabel, isRoutedSource, OSRM_ATTRIBUTION, type LatLng } from "../lib/geo";

const STEPS = ["Delivery details", "Quote & pay"];
const initial: BookingDraft = {
  senderName: "", senderPhone: "", recipientName: "", recipientPhone: "",
  pickupArea: "Osu", pickupAddress: "", pickupLandmark: "",
  pickupLat: 5.556, pickupLng: -0.182,
  dropoffArea: "Labadi", dropoffAddress: "", dropoffLandmark: "",
  ghanaPostGps: "", dropoffLat: 5.564, dropoffLng: -0.143,
  category: "PARCEL", description: "", weightKg: 1, sizeBand: "SMALL",
  declaredValuePesewas: 0, protectionSelected: false, fragile: false,
  prohibitedAttested: false, paymentMethod: "COD_CASH",
  deliveryFeePayer: "RECIPIENT", codAmountPesewas: 0,
};

export default function BookPage() {
  const [params] = useSearchParams();
  const [step, setStep] = useState(0);
  const [d, setD] = useState<BookingDraft>(() => {
    const pick = PRESET_PLACES.find((x) => x.area === params.get("pickup"));
    const drop = PRESET_PLACES.find((x) => x.area === params.get("dropoff"));
    const cat = params.get("category");
    return { ...initial,
      ...(pick ? { pickupArea: pick.area, pickupLat: pick.latitude, pickupLng: pick.longitude } : {}),
      ...(drop ? { dropoffArea: drop.area, dropoffLat: drop.latitude, dropoffLng: drop.longitude } : {}),
      ...(cat ? { category: cat } : {}) };
  });
  const [declaredGhs, setDeclaredGhs] = useState("");
  const [codGhs, setCodGhs] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [quote, setQuote] = useState<CourierQuoteResponse | null>(null);
  const [order, setOrder] = useState<CourierOrderResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [activePin, setActivePin] = useState<PinId>("pickup");
  const [fatal, setFatal] = useState("");
  const [fatalAuth, setFatalAuth] = useState(false);
  const fatalRef = useRef<HTMLDivElement>(null);
  // Quote/confirm errors must be seen: scroll + focus the inline alert
  // instead of leaving it in a banner far above the button.
  useEffect(() => {
    if (fatal) fatalRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [fatal, step]);
  const [payConfig, setPayConfig] = useState<PaymentConfigResponse | null>(null);
  const [checkoutNote, setCheckoutNote] = useState("");
  useEffect(() => { api.getPaymentConfig().then(setPayConfig).catch(() => null); }, []);
  const momoAvailable = payConfig?.momo_available ?? false;
  const confirmKeyRef = useRef<{ quoteId: string; key: string } | null>(null);
  const confirmedRef = useRef<CourierOrderResponse | null>(null);
  useEffect(() => {
    if (payConfig && !payConfig.momo_available && d.paymentMethod !== "COD_CASH")
      setD((prev) => ({ ...prev, paymentMethod: "COD_CASH" }));
  }, [payConfig, d.paymentMethod]);
  useEffect(() => {
    if (!quote) return;
    const ms = new Date(quote.expires_at).getTime() - Date.now();
    const clear = () => { setQuote(null); setFatalAuth(false);
      setFatal("Quote expired — get a fresh exact quote."); };
    if (ms <= 0) { clear(); return; }
    const id = setTimeout(clear, ms);
    return () => clearTimeout(id);
  }, [quote]);
  const set = <K extends keyof BookingDraft>(k: K, v: BookingDraft[K]) => {
    setD((p) => ({ ...p, [k]: v })); setQuote(null);
    setErrors((prev) => {
      if (!prev[k as string]) return prev;
      const next = { ...prev }; delete next[k as string]; return next;
    });
  };
  // Raw GH₵ inputs: negatives/malformed amounts error inline immediately
  // (never silently become GH₵0), and caps are checked as the user types.
  function setAmount(which: "declared" | "cod", raw: string) {
    const { pesewas, error } = parseGhsAmount(raw);
    if (which === "declared") { setDeclaredGhs(raw); set("declaredValuePesewas", pesewas); }
    else { setCodGhs(raw); set("codAmountPesewas", pesewas); }
    const key = which === "declared" ? "declaredValue" : "codAmount";
    const draft = which === "declared"
      ? { ...d, declaredValuePesewas: pesewas } : { ...d, codAmountPesewas: pesewas };
    const live = error ?? validateBooking(draft)[key] ?? null;
    // An untouched/empty goods amount is only an error at quote time.
    const show = which === "cod" && raw.trim() === "" ? null : live;
    setErrors((prev) => {
      const next = { ...prev };
      if (show) next[key] = show; else delete next[key];
      return next;
    });
  }

  const zone = useMemo(() => checkZone(
    { latitude: d.pickupLat, longitude: d.pickupLng },
    { latitude: d.dropoffLat, longitude: d.dropoffLng }), [d]);
  const estimate = useMemo(() => quoteBreakdown({
    pickup: { latitude: d.pickupLat, longitude: d.pickupLng },
    dropoff: { latitude: d.dropoffLat, longitude: d.dropoffLng },
    paymentMethod: d.paymentMethod, deliveryFeePayer: d.deliveryFeePayer,
    codAmountPesewas: d.codAmountPesewas,
    declaredValuePesewas: d.declaredValuePesewas,
    protectionSelected: d.protectionSelected,
  }), [d]);

  const payload = (): CourierQuoteCreate => ({
    sender_name: d.senderName.trim(), sender_phone: normalizeGhanaPhone(d.senderPhone),
    recipient_name: d.recipientName.trim(), recipient_phone: normalizeGhanaPhone(d.recipientPhone),
    pickup: { address_text: d.pickupAddress.trim(), area: d.pickupArea, city: "Accra",
      landmark: d.pickupLandmark.trim(), ghana_post_gps: null,
      latitude: d.pickupLat, longitude: d.pickupLng },
    dropoff: { address_text: d.dropoffAddress.trim(), area: d.dropoffArea, city: "Accra",
      landmark: d.dropoffLandmark.trim(),
      ghana_post_gps: d.ghanaPostGps.trim() ? d.ghanaPostGps.trim().toUpperCase() : null,
      latitude: d.dropoffLat, longitude: d.dropoffLng },
    package: { category: d.category as CourierQuoteCreate["package"]["category"],
      description: d.description.trim(), weight_kg: d.weightKg,
      size_band: d.sizeBand as "SMALL" | "MEDIUM" | "LARGE",
      declared_value_pesewas: d.declaredValuePesewas, fragile: d.fragile,
      prohibited_items_attested: d.prohibitedAttested, attestation_version: "v1" },
    payment_method: d.paymentMethod,
    delivery_fee_payer: d.paymentMethod === "MOMO_PREPAID" ? "SENDER" : d.deliveryFeePayer,
    cod_amount_pesewas: d.paymentMethod === "MOMO_PREPAID" ? 0 : d.codAmountPesewas,
    declared_value_protection: d.protectionSelected,
    leave_at_door: false, leave_at_door_instruction: null,
  });

  function showFatal(e: unknown, fallback: string) {
    setFatalAuth(e instanceof ApiError && (e.status === 401 || e.status === 403));
    setFatal(e instanceof Error ? e.message : fallback);
  }
  async function getQuote() {
    const errs = validateBooking(d);
    const declaredErr = parseGhsAmount(declaredGhs).error;
    if (declaredErr) errs.declaredValue = declaredErr;
    const codErr = d.paymentMethod !== "MOMO_PREPAID"
      ? parseGhsAmount(codGhs).error : null;
    if (codErr) errs.codAmount = codErr;
    setErrors(errs);
    if (Object.keys(errs).length) {
      setFatalAuth(false);
      setFatal("Please fix the highlighted field(s) below, then get your exact quote.");
      setStep(bookingErrorStep(errs) >= 3 ? 1 : 0); // 2-screen: details vs quote
      return;
    }
    setBusy(true); setFatal(""); setFatalAuth(false);
    try { setQuote(await api.createQuote(payload())); }
    catch (e) { showFatal(e, "Could not get a quote."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!quote) return;
    if (new Date(quote.expires_at).getTime() <= Date.now()) {
      setQuote(null); setFatal("Quote expired — get a fresh exact quote."); return;
    }
    setBusy(true); setFatal(""); setFatalAuth(false);
    try {
      if (!confirmKeyRef.current || confirmKeyRef.current.quoteId !== quote.id)
        confirmKeyRef.current = { quoteId: quote.id, key: crypto.randomUUID() };
      const o = confirmedRef.current ?? await api.confirmOrder(
        quote.id, confirmKeyRef.current.key);
      confirmedRef.current = o; // retry must never re-confirm / lose the PIN
      if (d.paymentMethod === "MOMO_PREPAID") {
        try {
          const intent = await api.createPrepaidIntent(o.id);
          // So /book/payment-return can find this order even if Bachs
          // sends no query params back.
          savePendingPayment({ orderId: o.id, reference: o.reference,
            intentId: intent.id, at: Date.now() });
          if (API_MODE === "live" && intent.checkout_url) {
            window.location.assign(intent.checkout_url);
            return;
          }
          setCheckoutNote("SAMPLE Bachs checkout — in live mode you would now pay by Ghana MoMo on the secure Bachs page. No rider is searched until payment confirms.");
        } catch {
          setCheckoutNote("Order created, but MoMo checkout could not start. Keep your PIN below and retry payment from My orders — do not book again.");
        }
      }
      setOrder(o); setStep(1);
    } catch (e) { showFatal(e, "Could not confirm."); }
    finally { setBusy(false); }
  }
  function onPinChange(pin: PinId, pos: LatLng) {
    // A moved pin is no longer the preset area: label it honestly so an
    // order never reads "Osu" when its coordinates are somewhere else.
    if (pin === "pickup") { set("pickupLat", pos.latitude); set("pickupLng", pos.longitude); set("pickupArea", "Custom pin"); }
    else { set("dropoffLat", pos.latitude); set("dropoffLng", pos.longitude); set("dropoffArea", "Custom pin"); }
  }
  function onActivePinChange(pin: PinId) { setActivePin(pin); }
  // Address-search selection / saved place: set pin coords + address/area
  // together so the order text always matches the pin. Landmark is only
  // overwritten when the place carries one; manual fields stay editable.
  function applyPlace(which: "pickup" | "dropoff",
    place: AddressSuggestion | SavedPlace) {
    setActivePin(which);
    if (which === "pickup") {
      set("pickupLat", place.latitude); set("pickupLng", place.longitude);
      set("pickupArea", place.area); set("pickupAddress", place.addressText);
      if ("landmark" in place && place.landmark)
        set("pickupLandmark", place.landmark);
    } else {
      set("dropoffLat", place.latitude); set("dropoffLng", place.longitude);
      set("dropoffArea", place.area); set("dropoffAddress", place.addressText);
      if ("landmark" in place && place.landmark)
        set("dropoffLandmark", place.landmark);
    }
  }
  function goStep(next: number) {
    if (next > step) {
      // Block advancing with incomplete details: inline errors on every
      // missing/invalid field, stay on this screen.
      const errs = validateDetailsStep(d);
      const declaredErr = parseGhsAmount(declaredGhs).error;
      if (declaredErr) errs.declaredValue = declaredErr;
      setErrors(errs);
      if (Object.keys(errs).length) {
        setFatalAuth(false);
        setFatal("Please complete the highlighted field(s) before seeing the price.");
        requestAnimationFrame(() =>
          document.querySelector(".err")?.scrollIntoView({ behavior: "smooth", block: "center" }));
        return;
      }
      setFatal("");
    }
    setStep(next);
  }
  const samePlace = sameLocationWarning(d);
  const placeSelect = (which: "pickup" | "dropoff") => (
    <select aria-label={`${which} area`} value={which === "pickup" ? d.pickupArea : d.dropoffArea}
      onChange={(e) => {
        const p = PRESET_PLACES.find((x) => x.area === e.target.value);
        if (!p) return;
        if (which === "pickup") { set("pickupArea", p.area); set("pickupLat", p.latitude); set("pickupLng", p.longitude); }
        else { set("dropoffArea", p.area); set("dropoffLat", p.latitude); set("dropoffLng", p.longitude); }
      }}>
      {!PRESET_PLACES.some((p) => p.area ===
          (which === "pickup" ? d.pickupArea : d.dropoffArea)) &&
        <option value={which === "pickup" ? d.pickupArea : d.dropoffArea}>
          {which === "pickup" ? d.pickupArea : d.dropoffArea}
          {(which === "pickup" ? d.pickupArea : d.dropoffArea) === "Custom pin"
            ? " (map / my location)" : ""}</option>}
      {PRESET_PLACES.map((p) => <option key={p.area} value={p.area}>{p.label}</option>)}
    </select>
  );
  const err = (k: string) => errors[k] ? <div className="err" role="alert">{errors[k]}</div> : null;
  const fatalBox = fatal ? (
    <div className="warn" role="alert" ref={fatalRef} tabIndex={-1}>
      {fatal}{" "}
      {fatalAuth && <Link to="/auth">Sign in to continue</Link>}
    </div>) : null;

  if (order) return (
    <main className="wrap">
      <div className="ok"><h2>Booked — {order.reference}</h2>
        <p>{checkoutNote || "We are finding your rider. The recipient gets an SMS with the tracking link and PIN."}</p></div>
      <section className="card"><h3>Delivery PIN — shown once</h3>
        <div className="pin" aria-label="Delivery PIN">{order.delivery_pin ?? "••••"}</div>
        <p className="hint">The recipient gives this 4-digit PIN to the rider at the door.
          It will not be shown again here. Pickup code for you: <strong>{order.pickup_code ?? "—"}</strong></p>
        {order.tracking_url && <p>Tracking link: <Link to={order.tracking_url}>{order.tracking_url}</Link></p>}
        <p>Total to collect at the door: <strong>{ghs(order.total_collectable_pesewas)}</strong></p>
        <div className="row"><Link className="btn" to="/orders">My orders</Link>
          <button className="btn ghost" onClick={() => { setOrder(null); setQuote(null); confirmedRef.current = null; confirmKeyRef.current = null; setStep(0); }}>Book another</button></div>
      </section>
    </main>
  );

  return (
    <main className="wrap">
      <div className="hero"><h1>Your Delivery. Your Way.</h1>
        <p>YENKOPA. Let's Get Moving. Pilot zone: {PILOT_ZONE_NAME}. Base GH₵10 + GH₵2/km, minimum GH₵16. No surge — price you see is the price.</p></div>
      <div className="steps">{STEPS.map((s, i) =>
        <span key={s} className={`step ${i === step ? "on" : ""}`}>{i + 1}. {s}</span>)}</div>
      {!zone.bothInZone && (
        <div className="warn"><strong>Outside the pilot zone?</strong>{" "}
          {!zone.pickupInZone && "Pickup "}{!zone.pickupInZone && !zone.dropoffInZone && "and "}
          {!zone.dropoffInZone && "dropoff "}looks outside {PILOT_ZONE_NAME}.
          We may not find a rider yet — you can still request, or join the waitlist via support.</div>)}

      {samePlace && <div className="warn" role="alert">{samePlace}</div>}
      {true && (
        <PinDropPanel
          pickup={{ latitude: d.pickupLat, longitude: d.pickupLng }}
          dropoff={{ latitude: d.dropoffLat, longitude: d.dropoffLng }}
          activePin={step === 1 ? null : activePin}
          onActivePinChange={onActivePinChange}
          onPinChange={onPinChange}
          distanceM={estimate.distanceM}
          deliveryFeePesewas={estimate.deliveryFeePesewas}
          etaMinMinutes={estimate.etaMinMinutes}
          etaMaxMinutes={estimate.etaMaxMinutes} />
      )}

      {step === 0 && <section className="card"><h2>Pickup</h2>{fatalBox}
        <label>Your name</label><input value={d.senderName} onChange={(e) => set("senderName", e.target.value)} autoComplete="name" />{err("senderName")}
        <label>Your phone (MoMo number)</label><input value={d.senderPhone} onChange={(e) => set("senderPhone", e.target.value)} inputMode="tel" placeholder="024 000 0000" />{err("senderPhone")}
        <AddressSearch label="Search pickup address"
          placeholder="Start typing a place or street in Accra"
          onSelect={(s) => applyPlace("pickup", s)} />
        <label>Pickup area</label>{placeSelect("pickup")}
        <label>Pickup address</label><input value={d.pickupAddress} onChange={(e) => set("pickupAddress", e.target.value)} placeholder="House / shop / office" />{err("pickupAddress")}
        <label>Nearby landmark</label><input value={d.pickupLandmark} onChange={(e) => set("pickupLandmark", e.target.value)} placeholder="e.g. Opposite the filling station" />{err("pickupLandmark")}
        </section>}

      {step === 0 && <section className="card"><h2>Dropoff & recipient</h2>
        <label>Recipient name</label><input value={d.recipientName} onChange={(e) => set("recipientName", e.target.value)} />{err("recipientName")}
        <label>Recipient phone</label><input value={d.recipientPhone} onChange={(e) => set("recipientPhone", e.target.value)} inputMode="tel" placeholder="055 000 0000" />{err("recipientPhone")}
        <AddressSearch label="Search dropoff address"
          placeholder="Start typing a place or street in Accra"
          onSelect={(s) => applyPlace("dropoff", s)} />
        <label>Dropoff area</label>{placeSelect("dropoff")}
        <label>Delivery address</label><input value={d.dropoffAddress} onChange={(e) => set("dropoffAddress", e.target.value)} />{err("dropoffAddress")}
        <label>Nearby landmark</label><input value={d.dropoffLandmark} onChange={(e) => set("dropoffLandmark", e.target.value)} />{err("dropoffLandmark")}
        <label>GhanaPost GPS code (optional)</label>
        <input value={d.ghanaPostGps} onChange={(e) => set("ghanaPostGps", e.target.value.toUpperCase())} placeholder="GA-123-4567" />{err("ghanaPostGps")}
        </section>}

      {step === 0 && <SavedPlaces
        pickup={{ addressText: d.pickupAddress.trim() || d.pickupArea,
          area: d.pickupArea, latitude: d.pickupLat, longitude: d.pickupLng,
          landmark: d.pickupLandmark.trim() || null }}
        dropoff={{ addressText: d.dropoffAddress.trim() || d.dropoffArea,
          area: d.dropoffArea, latitude: d.dropoffLat, longitude: d.dropoffLng,
          landmark: d.dropoffLandmark.trim() || null }}
        pickupContact={{ name: d.senderName, phone: d.senderPhone }}
        dropoffContact={{ name: d.recipientName, phone: d.recipientPhone }}
        onUse={applyPlace} />}

      {step === 0 && <section className="card"><h2>Package</h2>
        <label>Category</label>
        <select value={d.category} onChange={(e) => set("category", e.target.value)}>
          <option value="PARCEL">Parcel</option><option value="FOOD">Food</option>
          <option value="ELECTRONICS">Electronics</option><option value="CLOTHING">Clothing</option>
          <option value="FRAGILE_GOODS">Fragile goods</option><option value="OTHER">Other</option></select>
        <label>What is inside?</label><input value={d.description} onChange={(e) => set("description", e.target.value)} />{err("description")}
        <div className="grid two"><div><label>Weight (kg, max 15)</label>
          <input type="number" min="0.1" max="15" step="0.1" value={d.weightKg}
            onChange={(e) => set("weightKg", Number(e.target.value))} />{err("weightKg")}</div>
          <div><label>Size</label><select value={d.sizeBand} onChange={(e) => set("sizeBand", e.target.value)}>
            <option value="SMALL">Small</option><option value="MEDIUM">Medium</option>
            <option value="LARGE">Large</option></select></div></div>
        <label>Declared value (GH₵)</label>
        <input inputMode="decimal" value={declaredGhs} placeholder="0"
          onChange={(e) => setAmount("declared", e.target.value)} aria-invalid={!!errors.declaredValue} />{err("declaredValue")}
        <p className="hint">Included cover up to GH₵250 of declared value. Declared over GH₵500 needs protection.</p>
        <label className="check"><input type="checkbox" checked={d.protectionSelected}
          onChange={(e) => set("protectionSelected", e.target.checked)} />
          <span>Add protection — 3% of declared value (min GH₵5), covers full declared value up to GH₵2,000.</span></label>
        <label className="check"><input type="checkbox" checked={d.fragile}
          onChange={(e) => set("fragile", e.target.checked)} /><span>Fragile — handle with care.</span></label>
        <label className="check"><input type="checkbox" checked={d.prohibitedAttested}
          onChange={(e) => set("prohibitedAttested", e.target.checked)} />
          <span>I confirm this parcel contains no prohibited items (no letters/documents for others,
            alcohol, medication, dangerous or illegal goods).</span></label>{err("prohibitedAttested")}
        <div className="sticky-price"><span>Estimated delivery fee <strong>{ghs(estimate.deliveryFeePesewas)}</strong> · exact quote next</span><button className="btn" onClick={() => goStep(1)}>See price & pay</button></div></section>}

      {step === 1 && <section className="card"><h2>Quote & payment</h2>
        {([["COD_CASH", "Pay at the door — cash", "Recipient pays goods + delivery in cash. GH₵2 cash-handling fee. Goods up to GH₵500."],
           ["COD_MOMO", "Pay at the door — MoMo", "Recipient pays exact amount by MoMo at the door (QR/link). Goods up to GH₵2,000. Sender bears the Bachs 3.5% fee, deducted from sender payout."],
           ["MOMO_PREPAID", "Prepay delivery by MoMo", "Sender prepays the delivery fee by Ghana MoMo on secure Bachs checkout. Rider search starts only after payment confirms."]] as Array<[PaymentMethod, string, string]>)
          .map(([m, title, sub]) => (
            <label key={m} className={`radio-card ${d.paymentMethod === m ? "sel" : ""}`}>
              <input type="radio" name="pay" disabled={m !== "COD_CASH" && !momoAvailable} checked={d.paymentMethod === m}
                onChange={() => { set("paymentMethod", m); if (m === "MOMO_PREPAID") set("deliveryFeePayer", "SENDER");
                  const codLive = parseGhsAmount(codGhs).error
                    ?? validateBooking({ ...d, paymentMethod: m }).codAmount;
                  setErrors((prev) => { const next = { ...prev };
                    if (codLive && codGhs.trim() !== "") next.codAmount = codLive;
                    else delete next.codAmount; return next; }); }} />{" "}
              {title}<div className="hint">{sub}</div></label>))}
        {!momoAvailable && <div className="warn">MoMo payments are temporarily unavailable — pay at the door in cash. Your courier still runs.</div>}
        {d.paymentMethod !== "MOMO_PREPAID" && <>
          <label>Goods amount recipient pays (GH₵)</label>
          <input inputMode="decimal" value={codGhs} placeholder="e.g. 150"
            onChange={(e) => setAmount("cod", e.target.value)} aria-invalid={!!errors.codAmount} />{err("codAmount")}
          <label>Who pays the delivery fee?</label>
          <select value={d.deliveryFeePayer} onChange={(e) => set("deliveryFeePayer", e.target.value as "SENDER" | "RECIPIENT")}>
            <option value="RECIPIENT">Recipient (at the door)</option>
            <option value="SENDER">Sender (prepaid separately)</option></select></>}
        <table aria-label="Price breakdown"><tbody>
          {quote ? <>
          <tr><td>Pickup → dropoff distance ({distanceSourceLabel(quote.distance_source)})</td><td>{(quote.distance_m / 1000).toFixed(1)} km</td></tr>
          <tr><td>Delivery fee (quote locked)</td><td>{ghs(quote.delivery_fee_pesewas)}</td></tr>
          <tr><td>Rider → pickup</td><td>Known after rider assigned</td></tr>
          <tr><td>ETA</td><td>{quote.eta_minutes != null
            ? `${quote.eta_minutes} min by road route`
            : "Unavailable — straight-line distance estimate"}</td></tr>
          </> : <>
          <tr><td>Pickup → dropoff distance (straight-line estimate)</td><td>{(estimate.distanceM / 1000).toFixed(1)} km</td></tr>
          <tr><td>Delivery fee (estimate — exact quote below)</td><td>{ghs(estimate.deliveryFeePesewas)}</td></tr>
          <tr><td>Rider → pickup</td><td>Known after rider assigned</td></tr>
          <tr><td>ETA (straight-line estimate)</td><td>{estimate.etaMinMinutes}–{estimate.etaMaxMinutes} min</td></tr>
          </>}
          {estimate.codFeePesewas > 0 && <tr><td>Cash COD fee</td><td>{ghs(estimate.codFeePesewas)}</td></tr>}
          {estimate.codMomoSenderFeePesewas > 0 &&
            <tr><td>COD MoMo fee 3.5% (sender bears)</td><td>{ghs(estimate.codMomoSenderFeePesewas)}</td></tr>}
          {estimate.protectionFeePesewas > 0 &&
            <tr><td>Protection (cover to {ghs(estimate.coverCapPesewas)})</td><td>{ghs(estimate.protectionFeePesewas)}</td></tr>}
          <tr className="total"><td>Collect at the door</td><td>{ghs(quote ? quote.total_collectable_pesewas : estimate.totalCollectablePesewas)}</td></tr>
        </tbody></table>
        <p className="hint">Before you confirm: included cover up to GH₵250 (more with protection).
          Cancel after rider is en route: GH₵8. Waiting: first 5 min free, then GH₵0.40/min (cap GH₵8).
          Return fare uses the same formula, capped at the original fee. No surge.</p>
        {quote && <div className="ok">Quote locked until {new Date(quote.expires_at).toLocaleTimeString()} —
          fee {ghs(quote.delivery_fee_pesewas)}, collect {ghs(quote.total_collectable_pesewas)}.
          Distance: {distanceSourceLabel(quote.distance_source)}.
          {isRoutedSource(quote.distance_source) && <> {OSRM_ATTRIBUTION}.</>}</div>}
        {fatalBox}
        <div className="row"><button className="btn ghost" onClick={() => setStep(0)}>Back to details</button>
          {!quote
            ? <button className="btn amber" disabled={busy} onClick={getQuote}>{busy ? "Pricing…" : "Get exact quote"}</button>
            : <button className="btn" disabled={busy} onClick={confirm}>{busy ? "Booking…" : "Confirm booking"}</button>}
        </div></section>}
    </main>
  );
}
