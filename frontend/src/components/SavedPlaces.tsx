/**
 * Saved places for booking: name the current pickup/dropoff, reuse it
 * for either end of a later booking, delete it.
 *
 * Places sync to the account (backend /customers/me/addresses) so they
 * appear on other devices. This browser's localStorage copy is the
 * honest fallback, never silently presented as synced:
 * - saved before sync existed, while offline, or without the contact
 *   name/phone the backend requires -> "This device only", with a
 *   Sync button once a contact is available;
 * - account list cannot load -> device places shown, error + Retry;
 * - a synced save/delete that fails keeps the place and says so.
 * Saving is offered only while signed in; signing out hides the list.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, API_MODE, hasSession } from "../api";
import { AUTH_CHANGED_EVENT } from "../lib/auth";
import { normalizeGhanaPhone } from "../lib/validation";
import {
  accountPlaceWithLabel, addressToSavedPlace, createSavedPlacesStore,
  devicePlacesToSync, hasSyncContact, mergeSavedPlaces,
  savedPlaceToAddressPayload, validateSavedPlaceInput,
  type PlaceContact, type SavedPlace, type SavedPlaceInput,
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
  /** Contact saved with a pickup place (booking sender) / dropoff
   *  place (booking recipient). The backend requires name + phone. */
  pickupContact: PlaceContact;
  dropoffContact: PlaceContact;
  onUse: (which: "pickup" | "dropoff", place: SavedPlace) => void;
}

type SyncState = "loading" | "synced" | "error";

const normalized = (c: PlaceContact): PlaceContact => ({
  name: c.name.trim(), phone: normalizeGhanaPhone(c.phone.trim()),
});

export default function SavedPlaces(props: SavedPlacesProps) {
  const store = useMemo(() => createSavedPlacesStore(), []);
  const [signedIn, setSignedIn] = useState(() => hasSession());
  const [account, setAccount] = useState<SavedPlace[]>([]);
  const [device, setDevice] = useState<SavedPlace[]>(() => store.list());
  const [syncState, setSyncState] = useState<SyncState>("loading");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const loadSeq = useRef(0);

  const loadAccount = useCallback(async () => {
    const seq = ++loadSeq.current;
    setSyncState("loading");
    try {
      const rows = await api.listSavedAddresses();
      if (seq !== loadSeq.current) return;
      setAccount(rows.map(addressToSavedPlace)
        .filter((p): p is SavedPlace => p !== null));
      if (syncState === "synced") setSyncState("synced");
      else void loadAccount(); // list was incomplete; reload it whole
    } catch {
      if (seq !== loadSeq.current) return;
      setAccount([]);
      setSyncState("error");
    }
  }, []);

  useEffect(() => {
    const onChange = () => {
      const nowSignedIn = hasSession();
      setSignedIn(nowSignedIn);
      setDevice(store.list());
      if (nowSignedIn) void loadAccount();
      else { loadSeq.current++; setAccount([]); }
    };
    onChange();
    window.addEventListener(AUTH_CHANGED_EVENT, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [store, loadAccount]);

  const places = useMemo(
    () => mergeSavedPlaces(account, device), [account, device]);
  const pendingSync = useMemo(
    () => (syncState === "synced"
      ? devicePlacesToSync(account, device) : []),
    [account, device, syncState]);
  const senderContact = normalized(props.pickupContact);

  if (!signedIn) {
    return (
      <section className="card" aria-label="Saved places">
        <h2>Saved places</h2>
        <p className="hint">
          <Link to="/auth">Sign in</Link> to save places like Home or Shop
          to your account and reuse them for pickup or dropoff on any device.
        </p>
      </section>
    );
  }

  /** Upload one place; updates the same-named account place if present. */
  async function upload(input: SavedPlaceInput, contact: PlaceContact) {
    const payload = savedPlaceToAddressPayload(input, contact);
    const existing = accountPlaceWithLabel(account, input.label);
    const row = existing
      ? await api.updateSavedAddress(existing.id, payload)
      : await api.createSavedAddress(payload);
    const saved = addressToSavedPlace(row);
    if (!saved) throw new Error("Saved place could not be read back.");
    setAccount((prev) => [saved,
      ...prev.filter((p) => p.id !== saved.id)]);
    return saved;
  }

  function saveOnDevice(input: SavedPlaceInput, contact: PlaceContact) {
    setDevice(store.add({
      ...input,
      contactName: contact.name || null,
      contactPhone: contact.phone || null,
    }));
  }

  async function save(which: "pickup" | "dropoff") {
    const snapshot = which === "pickup" ? props.pickup : props.dropoff;
    const contact = normalized(
      which === "pickup" ? props.pickupContact : props.dropoffContact);
    const input: SavedPlaceInput = { label: name, ...snapshot };
    setError(""); setNote("");
    const invalid = validateSavedPlaceInput(input);
    if (invalid) { setError(invalid); return; }
    if (!hasSyncContact(contact)) {
      try {
        saveOnDevice(input, contact);
        setNote(`Saved “${name.trim()}” on this device only. Add the `
          + `${which === "pickup" ? "sender" : "recipient"} name and a `
          + "valid Ghana phone above, then use Sync to put it on your "
          + "account.");
        setName("");
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not save that place.");
      }
      return;
    }
    setBusy(true);
    try {
      await upload(input, contact);
      // Confirmed on the account: drop any same-named device copy so
      // the list shows one synced place, not a stale duplicate.
      const stale = device.filter(
        (p) => p.label.toLowerCase() === name.trim().toLowerCase());
      let nextDevice = device;
      for (const p of stale) nextDevice = store.remove(p.id);
      setDevice(nextDevice);
      setSyncState("synced");
      setNote(API_MODE === "mock"
        ? `Saved “${name.trim()}” (sample mode — not a real account).`
        : `Saved “${name.trim()}” to your account — it will appear on `
          + "your other devices.");
      setName("");
    } catch {
      try {
        saveOnDevice(input, contact);
        setError(`Could not sync “${name.trim()}” to your account, so it `
          + "is saved on this device only. Check your connection and "
          + "use Sync to try again.");
        setName("");
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not save that place.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function syncDevicePlaces() {
    setError(""); setNote("");
    setBusy(true);
    let synced = 0;
    let failed = 0;
    let nextDevice = device;
    // Sequential: each upload may update a same-named account place,
    // and a partial failure must leave the rest honestly device-only.
    for (const place of pendingSync) {
      const contact = normalized({
        name: place.contactName ?? senderContact.name,
        phone: place.contactPhone ?? senderContact.phone,
      });
      if (!hasSyncContact(contact)) { failed++; continue; }
      try {
        await upload(place, contact);
        nextDevice = store.remove(place.id);
        synced++;
      } catch {
        failed++;
      }
    }
    setDevice(nextDevice);
    setBusy(false);
    if (synced) {
      setNote(`Synced ${synced} place${synced === 1 ? "" : "s"} to your `
        + "account.");
    }
    if (failed) {
      setError(`${failed} place${failed === 1 ? "" : "s"} could not sync `
        + "and remain on this device only. Add your name and a valid "
        + "Ghana phone above, check your connection, and try again.");
    }
  }

  function use(which: "pickup" | "dropoff", place: SavedPlace) {
    setError("");
    props.onUse(which, place);
    setNote(`“${place.label}” set as ${which} — check the pin and landmark.`);
  }

  async function remove(place: SavedPlace) {
    setError(""); setNote("");
    if (place.source !== "account") {
      try {
        setDevice(store.remove(place.id));
        setNote(`Deleted “${place.label}” from this device.`);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not delete that place.");
      }
      return;
    }
    setBusy(true);
    try {
      await api.deleteSavedAddress(place.id);
      setAccount((prev) => prev.filter((p) => p.id !== place.id));
      setNote(`Deleted “${place.label}” from your account.`);
    } catch {
      setError(`Could not delete “${place.label}” from your account — `
        + "it is still saved. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-label="Saved places">
      <h2>Saved places</h2>
      {API_MODE === "mock"
        ? <p className="hint">Sample mode: saved places are sample data
            in this session only, not a real account.</p>
        : syncState === "loading"
          ? <p className="hint" aria-live="polite">
              Loading places saved to your account…</p>
          : syncState === "error"
            ? <p className="hint">
                Could not load places from your account — showing this
                device only.{" "}
                <button type="button" className="btn ghost small"
                  disabled={busy} onClick={() => void loadAccount()}>
                  Retry</button>
              </p>
            : <p className="hint">
                Places marked “On your account” appear on your other
                devices. “This device only” places have not synced yet.
              </p>}
      {places.length === 0
        ? <p className="hint">No saved places yet. Set a pickup or dropoff
            above, name it, and save it.</p>
        : (
          <ul className="saved-places">
            {places.map((place) => (
              <li key={`${place.source ?? "device"}-${place.id}`}>
                <div>
                  <strong>{place.label}</strong>{" "}
                  <span className="hint">
                    {place.source === "account"
                      ? "On your account" : "This device only"}
                  </span>
                  <div className="hint">
                    {place.addressText} · {place.area}
                    {place.landmark ? ` · near ${place.landmark}` : ""}
                  </div>
                </div>
                <div className="row">
                  <button type="button" className="btn ghost small"
                    disabled={busy} onClick={() => use("pickup", place)}>
                    Use for pickup</button>
                  <button type="button" className="btn ghost small"
                    disabled={busy} onClick={() => use("dropoff", place)}>
                    Use for dropoff</button>
                  <button type="button" className="btn ghost small"
                    disabled={busy}
                    aria-label={`Delete saved place ${place.label}`}
                    onClick={() => void remove(place)}>
                    Delete</button>
                </div>
              </li>
            ))}
          </ul>
        )}
      {pendingSync.length > 0 && (
        <div className="row">
          <button type="button" className="btn ghost" disabled={busy}
            onClick={() => void syncDevicePlaces()}>
            {busy ? "Syncing…" : `Sync ${pendingSync.length} device `
              + `place${pendingSync.length === 1 ? "" : "s"} to my account`}
          </button>
        </div>
      )}
      <label htmlFor="saved-place-name">Save current place as</label>
      <input id="saved-place-name" value={name} maxLength={40}
        placeholder="e.g. Home, Shop, Mum's place"
        onChange={(e) => setName(e.target.value)} />
      <div className="row">
        <button type="button" className="btn ghost"
          disabled={!name.trim() || busy}
          onClick={() => void save("pickup")}>
          Save pickup</button>
        <button type="button" className="btn ghost"
          disabled={!name.trim() || busy}
          onClick={() => void save("dropoff")}>
          Save dropoff</button>
      </div>
      {error && <div className="err" role="alert">{error}</div>}
      {note && <p className="hint" aria-live="polite">{note}</p>}
    </section>
  );
}
