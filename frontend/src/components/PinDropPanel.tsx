/**
 * Booking pin-drop panel (F2): pickup/dropoff pins on the lazy Leaflet map,
 * pilot-zone in/out indicator, reverse-geocoded label (Nominatim in live
 * mode, SAMPLE label in mock mode — no network), route distance/fee strip
 * using the straight-line estimate (haversine x 1.3, GH₵10 + GH₵2/km,
 * min GH₵16) — the exact quote may price on a routed road distance,
 * and "Use my location" with honest error states. Manual landmark and
 * GhanaPost fields stay in the form below — the pin never replaces them.
 */
import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { API_MODE } from "../api";
import { isInPilotZone, PILOT_ZONE_NAME } from "../lib/geofence";
import {
  createReverseGeocoder, sampleReverseLabel, NOMINATIM_ATTRIBUTION,
  type ReverseGeocodeResult,
} from "../lib/geocode";
import { formatCoords, formatDistanceKm, type LatLng } from "../lib/geo";
import { ghs } from "../lib/pricing";
import type { PinId } from "./map/MapView";

const MapView = lazy(() => import("./map/MapView"));

// One shared geocoder: debounce + cache + >=1 s between Nominatim calls.
const geocoder = createReverseGeocoder({
  baseUrl: import.meta.env.VITE_NOMINATIM_URL,
});

export interface PinDropPanelProps {
  pickup: LatLng;
  dropoff: LatLng;
  activePin: PinId | null; // null = read-only (quote step)
  onActivePinChange?: (pin: PinId) => void;
  onPinChange?: (pin: PinId, position: LatLng) => void;
  distanceM: number;
  deliveryFeePesewas: number;
  etaMinMinutes: number;
  etaMaxMinutes: number;
}

function useReverseLabel(point: LatLng): ReverseGeocodeResult | null {
  const [result, setResult] = useState<ReverseGeocodeResult | null>(null);
  const key = `${point.latitude.toFixed(5)},${point.longitude.toFixed(5)}`;
  useEffect(() => {
    let live = true;
    if (API_MODE === "mock") {
      setResult(sampleReverseLabel(point)); // SAMPLE, no network in mock mode
      return;
    }
    setResult(null);
    geocoder.lookup(point).then((r) => { if (live) setResult(r); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return result;
}

export default function PinDropPanel(props: PinDropPanelProps) {
  const { pickup, dropoff, activePin } = props;
  const [geoError, setGeoError] = useState("");
  const [locating, setLocating] = useState(false);
  const pickupIn = useMemo(() => isInPilotZone(pickup), [pickup]);
  const dropoffIn = useMemo(() => isInPilotZone(dropoff), [dropoff]);
  const activePoint = activePin === "dropoff" ? dropoff : pickup;
  const label = useReverseLabel(activePoint);
  const readOnly = activePin === null;
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);

  function useMyLocation() {
    if (!activePin || !props.onPinChange) return;
    setGeoError("");
    if (!window.isSecureContext) {
      setGeoError("Location needs a secure (HTTPS) page. Drop the pin on the map instead.");
      return;
    }
    if (!navigator.geolocation) {
      setGeoError("Location is not available on this device. Drop the pin on the map instead.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        if (!mounted.current) return;
        setLocating(false);
        props.onPinChange?.(activePin,
          { latitude: pos.coords.latitude, longitude: pos.coords.longitude });
      },
      (err) => {
        if (!mounted.current) return;
        setLocating(false);
        setGeoError(
          err.code === err.PERMISSION_DENIED
            ? "Location permission was denied. Drop the pin on the map, or allow location in your browser settings."
            : err.code === err.TIMEOUT
              ? "Location timed out — GPS signal may be weak. Try again outdoors, or drop the pin on the map."
              : "Could not get your location. Drop the pin on the map instead.");
      },
      { timeout: 10000, maximumAge: 60000 });
  }

  const tab = (pin: PinId, title: string, inside: boolean) => (
    <button type="button" key={pin}
      className={`pin-tab ${activePin === pin ? "on" : ""}`}
      aria-pressed={activePin === pin}
      onClick={() => props.onActivePinChange?.(pin)}>
      {title}{" "}
      <span className={inside ? "in" : "out"}>
        {inside ? "· in pilot zone" : "· outside pilot zone"}
      </span>
    </button>
  );

  return (
    <section className="card" aria-label="Map pin-drop">
      <h3>{readOnly ? "Your route" : "Drop your pins"}</h3>
      {!readOnly && (
        <div className="pin-tabs" role="group" aria-label="Which pin to move">
          {tab("pickup", "P · Pickup", pickupIn)}
          {tab("dropoff", "D · Dropoff", dropoffIn)}
        </div>
      )}
      <Suspense fallback={<div className="map-fallback">Loading map…</div>}>
        <MapView
          pickup={pickup} dropoff={dropoff}
          activePin={activePin}
          onPinChange={readOnly ? undefined : props.onPinChange}
          onPinSelect={readOnly ? undefined : props.onActivePinChange}
          showZone showRoute heightPx={320}
          ariaLabel={`Map of ${PILOT_ZONE_NAME} with pickup and dropoff pins`} />
      </Suspense>
      {!readOnly && (
        <p className="hint">
          Tap the map to move the {activePin} pin, or drag either pin.
          The dashed outline is the pilot zone ({PILOT_ZONE_NAME}).
        </p>
      )}
      <div className="map-meta" aria-live="polite">
        <span className="pill">Pickup → dropoff: {formatDistanceKm(props.distanceM)} (straight-line estimate)</span>
        <span className="pill grey">Rider → pickup distance is known only after a rider is assigned</span>
        <span className="pill">Delivery fee {ghs(props.deliveryFeePesewas)}</span>
        <span className="pill grey">ETA {props.etaMinMinutes}–{props.etaMaxMinutes} min (straight-line estimate)</span>
        <span className={`pill ${pickupIn && dropoffIn ? "" : "amber"}`}>
          {pickupIn && dropoffIn ? "Both pins in pilot zone" : "A pin is outside the pilot zone"}
        </span>
      </div>
      {!readOnly && (
        <>
          <p className="hint">
            {activePin === "pickup" ? "Pickup" : "Dropoff"} pin: {formatCoords(activePoint)}
            {label?.label
              ? <> — {label.label}</>
              : label
                ? <> — address lookup unavailable; your landmark below is what the rider follows.</>
                : <> — looking up address…</>}
            {(label?.source === "nominatim" || label?.source === "cache") &&
              <><br />{NOMINATIM_ATTRIBUTION}</>}
          </p>
          {geoError && <div className="warn" role="alert">{geoError}</div>}
          <div className="row">
            <button type="button" className="btn ghost" disabled={locating}
              onClick={useMyLocation}>
              {locating ? "Finding you…" : `Use my location for ${activePin}`}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
