import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { parseTrackingInput } from "../lib/guestTracking";

/** Public guest tracking entry (/track): no account needed. The
 *  recipient pastes the SMS tracking link (or its token) and is
 *  routed to the live recipient view at /t/:token. */
export default function TrackEntryPage() {
  const nav = useNavigate();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  return (
    <main className="wrap">
      <section className="card" style={{ maxWidth: 520, margin: "2rem auto" }}>
        <h1>Track a delivery</h1>
        <p className="hint">No account needed. Paste the tracking link from
          the SMS we sent the recipient, or enter the tracking token at
          the end of that link.</p>
        {error && <div className="warn" role="alert">{error}</div>}
        <form onSubmit={(e) => {
          e.preventDefault();
          const result = parseTrackingInput(value);
          if (result.ok) nav(result.path);
          else setError(result.error);
        }}>
          <label>Tracking link or token</label>
          <input value={value} onChange={(e) => { setValue(e.target.value); setError(""); }}
            placeholder="Paste your tracking link here" autoComplete="off"
            autoCapitalize="off" spellCheck={false} />
          <p><button className="btn block" type="submit" disabled={!value.trim()}>
            Track delivery</button></p>
        </form>
        <p className="hint">Sent the parcel yourself?{" "}
          <Link to="/orders">Sign in and track from My orders</Link>.
          Keep your 4-digit delivery PIN private — tracking never asks for it.</p>
      </section>
    </main>
  );
}
