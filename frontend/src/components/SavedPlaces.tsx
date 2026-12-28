/**
 * Saved places for booking (P3): name the current pickup/dropoff, reuse
 * it for either end of a later booking, delete it.
 *
 * Storage is this browser's localStorage only (lib/places) — places are
 * saved on this device, NOT synced to the account, and the card says so.
 * Saving is offered only while signed in; signing out hides the list.
 */
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { hasSession } from "../api";
import { AUTH_CHANGED_EVENT } from "../lib/auth";
import {
  createSavedPlacesStore, type SavedPlace,
} from "../lib/places";

export interface PlaceSnapshot {
  addressText: string;
  area: string;
  latitude: number;
  longitude: number;
  landmark: string | null;
}

export interface SavedPlacesProps {
  pickup: PlaceSnapshot;
  dropoff: PlaceSnapshot;
  onUse: (which: "pickup" | "dropoff", place: SavedPlace) => void;
}

export default function SavedPlaces(props: SavedPlacesProps) {
  const store = useMemo(() => createSavedPlacesStore(), []);
  const [signedIn, setSignedIn] = useState(() => hasSession());
  const [places, setPlaces] = useState<SavedPlace[]>(() => store.list());
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const onChange = () => {
      setSignedIn(hasSession());
      setPlaces(store.list());
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [store]);

  if (!signedIn) {
    return (
      <section className="card" aria-label="Saved places">
        <h2>Saved places</h2>
        <p className="hint">
          <Link to="/auth">Sign in</Link> to save places like Home or Shop
          and reuse them for pickup or dropoff.
        </p>
      </section>
    );
  }

  function save(which: "pickup" | "dropoff") {
    const snapshot = which === "pickup" ? props.pickup : props.dropoff;
    setError(""); setNote("");
    try {
      setPlaces(store.add({ label: name, ...snapshot }));
      setNote(`Saved “${name.trim()}” on this device.`);
      setName("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save that place.");
    }
  }

  function use(which: "pickup" | "dropoff", place: SavedPlace) {
    setError("");
    props.onUse(which, place);
    setNote(`“${place.label}” set as ${which} — check the pin and landmark.`);
  }

  function remove(place: SavedPlace) {
    setError("");
    try {
      setPlaces(store.remove(place.id));
      setNote(`Deleted “${place.label}”.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete that place.");
    }
  }

  return (
    <section className="card" aria-label="Saved places">
      <h2>Saved places</h2>
      <p className="hint">
        Saved on this device only (this browser) — not synced to your
        account, so they will not appear on another phone or browser.
      </p>
      {places.length === 0
        ? <p className="hint">No saved places yet. Set a pickup or dropoff
            above, name it, and save it.</p>
        : (
          <ul className="saved-places">
            {places.map((place) => (
              <li key={place.id}>
                <div>
                  <strong>{place.label}</strong>
                  <div className="hint">
                    {place.addressText} · {place.area}
                    {place.landmark ? ` · near ${place.landmark}` : ""}
                  </div>
                </div>
                <div className="row">
                  <button type="button" className="btn ghost small"
                    onClick={() => use("pickup", place)}>
                    Use for pickup</button>
                  <button type="button" className="btn ghost small"
                    onClick={() => use("dropoff", place)}>
                    Use for dropoff</button>
                  <button type="button" className="btn ghost small"
                    aria-label={`Delete saved place ${place.label}`}
                    onClick={() => remove(place)}>
                    Delete</button>
                </div>
              </li>
            ))}
          </ul>
        )}
      <label htmlFor="saved-place-name">Save current place as</label>
      <input id="saved-place-name" value={name} maxLength={40}
        placeholder="e.g. Home, Shop, Mum's place"
        onChange={(e) => setName(e.target.value)} />
      <div className="row">
        <button type="button" className="btn ghost"
          disabled={!name.trim()} onClick={() => save("pickup")}>
          Save pickup</button>
        <button type="button" className="btn ghost"
          disabled={!name.trim()} onClick={() => save("dropoff")}>
          Save dropoff</button>
      </div>
      {error && <div className="err" role="alert">{error}</div>}
      {note && <p className="hint" aria-live="polite">{note}</p>}
    </section>
  );
}
