import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type CourierOrderResponse } from "../api";
import { ghs } from "../lib/pricing";

const STATUS_LABEL: Record<string, string> = {
  SEARCHING: "Finding rider", ASSIGNED: "Rider assigned",
  ARRIVING_PICKUP: "Rider coming to pickup", PICKED_UP: "Picked up",
  EN_ROUTE: "On the way", ARRIVING_DROPOFF: "Arriving",
  UNABLE_TO_DELIVER: "Recipient unavailable", RETURNING: "Returning",
  DELIVERED: "Delivered", RETURNED: "Returned",
  CANCELLED_BY_SENDER: "Cancelled", CANCELLED_BY_RIDER: "Cancelled",
  CANCELLED_BY_SYSTEM: "Cancelled", EXPIRED_NO_RIDER: "No rider found",
};

export default function OrdersPage() {
  const [orders, setOrders] = useState<CourierOrderResponse[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api.listOrders().then(setOrders)
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load orders."));
  }, []);
  return (
    <main className="wrap">
      <h1>My orders</h1>
      {error && <div className="warn" role="alert">{error} <Link to="/auth">Sign in</Link></div>}
      {!orders && !error && <p className="hint">Loading…</p>}
      {orders?.length === 0 && <div className="card"><p>No deliveries yet.</p>
        <Link className="btn" to="/book">Book your first delivery</Link></div>}
      {orders?.map((o) => (
        <article className="card" key={o.id}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <strong>{o.reference}</strong>
            <span className={`pill ${o.status === "DELIVERED" ? "" : "amber"}`}>
              {STATUS_LABEL[o.status] ?? o.status}</span>
          </div>
          <table><tbody>
            <tr><td>Delivery fee</td><td>{ghs(o.delivery_fee_pesewas)}</td></tr>
            <tr><td>Payment</td><td>{o.payment_method.replaceAll("_", " ")} · {o.payment_state}</td></tr>
            <tr><td>Collect at door</td><td>{ghs(o.total_collectable_pesewas)}</td></tr>
            <tr><td>Booked</td><td>{new Date(o.created_at).toLocaleString()}</td></tr>
          </tbody></table>
          <p className="hint">The recipient tracks via the SMS link; their PIN
            is never shown again here.</p>
          {!["DELIVERED", "RETURNED", "EXPIRED_NO_RIDER"].includes(o.status) &&
            !o.status.startsWith("CANCELLED") && (
            <p><Link className="btn" to={`/orders/${o.id}/track`}>Track live</Link></p>)}
        </article>
      ))}
    </main>
  );
}
