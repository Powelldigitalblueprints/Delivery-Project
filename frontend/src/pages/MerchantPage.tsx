import { Link } from "react-router-dom";
import { EmptyState } from "../components/ui";

/** Merchant workspace shell (Phase 1). Bulk/settlements/invoices have no
 *  backend yet (plan B1) — shown as unavailable, never faked. Single
 *  deliveries use the existing courier booking flow. */
export default function MerchantPage() {
  return (
    <main className="wrap">
      <h1>Merchant workspace</h1>
      <p className="hint">Business delivery tools are being built in phases. What works today:</p>
      <div className="card">
        <h2>Send a delivery</h2>
        <p>Book a single delivery now with transparent pricing, PIN handover and cash or MoMo on delivery.</p>
        <Link className="btn" to="/book">Book a delivery</Link>{" "}
        <Link className="btn ghost" to="/orders">View orders</Link>
      </div>
      <EmptyState title="Bulk deliveries & COD settlements — coming soon">
        Spreadsheet upload, batch booking and settlement reports are not available yet.
        We will only switch them on when they work end to end.
      </EmptyState>
    </main>
  );
}
