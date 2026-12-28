import { useEffect, useState } from "react";
import { api, type TrackingRider } from "../api";
import { formatRatingAggregate } from "../lib/rating";
import {
  canRevealRiderContact, riderInitial, stablePhotoUrl,
  type PhotoCandidate,
} from "../lib/riderCard";
import { telHref } from "../lib/trust";

/**
 * Rider card on the tracking screen: approved profile photo (or
 * initial fallback), name, vehicle + plate, honest rating aggregate,
 * and — sender only, while actively assigned — a call action.
 *
 * The number is fetched on tap from the logged D7 reveal endpoint;
 * it is never part of the tracking payload. Recipients on the share
 * link see the card without a call action (no viewer to log).
 */
export default function RiderCard({ rider, audience, status, orderId,
  locationHint }: {
  rider: TrackingRider;
  audience: "recipient" | "sender";
  status: string;
  /** Sender's order id; required for the reveal call. */
  orderId?: string | null;
  locationHint?: string | null;
}) {
  const [photo, setPhoto] = useState<PhotoCandidate | null>(null);
  const [photoFailed, setPhotoFailed] = useState(false);
  const [phone, setPhone] = useState<string | null>(null);
  const [revealing, setRevealing] = useState(false);
  const [revealError, setRevealError] = useState("");

  useEffect(() => {
    const next = stablePhotoUrl(
      photo, rider.photo_url, rider.photo_url_expires_at, Date.now());
    if (next?.url !== photo?.url) {
      setPhoto(next);
      setPhotoFailed(false);
    }
  }, [photo, rider.photo_url, rider.photo_url_expires_at]);

  // A new assignment (different rider) must not keep the old number.
  // No rider id is exposed to clients, so identity is name + plate.
  useEffect(() => { setPhone(null); setRevealError(""); },
    [rider.first_name, rider.vehicle_registration, orderId]);

  const rating = formatRatingAggregate(rider.rating_average, rider.rating_count);
  const showCall = canRevealRiderContact(audience, status) && !!orderId;

  const reveal = async () => {
    if (!orderId || revealing) return;
    setRevealing(true); setRevealError("");
    try {
      const contact = await api.revealRiderContact(orderId);
      setPhone(contact.phone_e164);
    } catch (e) {
      setRevealError(e instanceof Error ? e.message
        : "Could not get your rider's number. Please try again.");
    } finally {
      setRevealing(false);
    }
  };

  return (
    <section className="card rider-card" aria-label="Your rider">
      {photo && !photoFailed ? (
        <img className="rider-avatar rider-photo" src={photo.url}
          alt={`Photo of your rider ${rider.first_name}`}
          onError={() => setPhotoFailed(true)} />
      ) : (
        <div className="rider-avatar" aria-hidden="true">
          {riderInitial(rider.first_name)}
        </div>
      )}
      <div>
        <h3>Your rider</h3>
        <p><strong>{rider.first_name}</strong>
          {rider.vehicle_colour && <> · {rider.vehicle_colour}</>}
          {rider.vehicle_type && <> {rider.vehicle_type}</>}</p>
        {rider.vehicle_registration &&
          <p className="plate">{rider.vehicle_registration}</p>}
        {rating && <p className="hint">Rider rating {rating}</p>}
        {locationHint && <p className="hint">{locationHint}</p>}
        {showCall && !phone && (
          <p>
            <button className="btn" onClick={() => void reveal()}
              disabled={revealing}>
              {revealing ? "Getting number…" : `Call ${rider.first_name}`}
            </button>
          </p>
        )}
        {showCall && phone && (
          <p>
            <a className="btn" href={telHref(phone)}>
              Call {rider.first_name} · {phone}
            </a>
          </p>
        )}
        {revealError && <p className="warn" role="status">{revealError}</p>}
        <p className="hint">
          {audience === "sender"
            ? "For safety, your rider's number is shared only while " +
              "they are assigned to this delivery, and each reveal is logged."
            : "For safety, contact details are shared only as authorised " +
              "for this delivery. Your rider can call you on arrival."}
        </p>
      </div>
    </section>
  );
}
