import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, API_MODE, ApiError, type CourierOrderResponse } from "../api";
import { ghs } from "../lib/pricing";
import {
  classifyOrder, clearPendingPayment, findReturnOrder, loadPendingPayment,
  parseReturnParams, savePendingPayment, type PaymentReturnState,
} from "../lib/paymentReturn";

const POLL_MS = 3000;
const MAX_POLLS = 20; // ~60s of webhook grace before offering retry

/**
 * Bachs success/cancel return landing (/book/payment-return).
 * The provider redirect proves nothing: poll the backend order until its
 * payment_state settles (webhook capture), then show paid / still-pending /
 * failed with a retry that mints a fresh prepaid intent for the SAME order.
 */
export default function PaymentReturnPage() {
  const [params] = useSearchParams();
  const hints = parseReturnParams(params);
  const stored = loadPendingPayment();
  const orderId = hints.orderId ?? stored?.orderId ?? null;
  const reference = hints.reference ?? stored?.reference ?? null;

  const [order, setOrder] = useState<CourierOrderResponse | null>(null);
  const [state, setState] = useState<PaymentReturnState>("pending");
  const [polls, setPolls] = useState(0);
  const [error, setError] = useState("");
  const [authNeeded, setAuthNeeded] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryNote, setRetryNote] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const check = useCallback(async (attempt: number) => {
    try {
      const orders = await api.listOrders();
      const found = findReturnOrder(orders, { orderId, reference });
      setOrder(found);
      const next = classifyOrder(found, hints.providerOutcome);
      setState(next);
      setPolls(attempt);
      if (next === "paid") { clearPendingPayment(); return; }
      if (next === "pending" && attempt < MAX_POLLS)
        timer.current = setTimeout(() => void check(attempt + 1), POLL_MS);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
        setAuthNeeded(true);
        setError("Sign in with the account you booked with so we can check this payment.");
      } else {
        setError(e instanceof Error ? e.message : "Could not check the payment status.");
      }
      setState("unknown");
    }
    // hints are stable for the life of this landing page
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderId, reference]);

  useEffect(() => {
    void check(0);
    return () => { if (timer.current) clearTimeout(timer.current); };
  }, [check]);

  async function retryPayment() {
    if (!order) return;
    setRetrying(true); setRetryNote("");
    try {
      // Existing intent API: mints a fresh Bachs checkout for this order;
      // backend refuses if the order is already PAID.
      const intent = await api.createPrepaidIntent(order.id);
      savePendingPayment({ orderId: order.id, reference: order.reference,
        intentId: intent.id, at: Date.now() });
      if (API_MODE === "live" && intent.checkout_url) {
        window.location.assign(intent.checkout_url);
        return;
      }
      setRetryNote("SAMPLE checkout — in live mode you would now pay by Ghana MoMo on the secure Bachs page.");
    } catch (e) {
      if (e instanceof Error && /already paid/i.test(e.message)) {
        setRetryNote("This order is already paid — refreshing its status.");
        void check(0);
      } else {
        setRetryNote(e instanceof Error
          ? `Payment could not restart: ${e.message} Your order is kept — do not book again.`
          : "Payment could not restart. Your order is kept — do not book again.");
      }
    } finally { setRetrying(false); }
  }

  const timedOut = state === "pending" && polls >= MAX_POLLS;
  return (
    <main className="wrap">
      <section className="card">
        <h2>Payment {state === "paid" ? "confirmed" : "status"}</h2>
        {order && <p>Order <strong>{order.reference}</strong> · delivery fee{" "}
          <strong>{ghs(order.delivery_fee_pesewas + order.protection_fee_pesewas)}</strong>
          {" "}· payment state: {order.payment_state.replaceAll("_", " ")}</p>}

        {state === "paid" && (
          <div className="ok" role="status">
            <strong>Paid — thank you.</strong> We are finding your rider now.
            The recipient gets an SMS with the tracking link and PIN.
          </div>)}
        {state === "pending" && !timedOut && (
          <div className="warn" role="status">
            <strong>Confirming your payment…</strong> MoMo confirmation can take
            a few seconds. Keep this page open — do not pay again and do not
            book again.
          </div>)}
        {timedOut && (
          <div className="warn" role="alert">
            <strong>Still not confirmed.</strong> If you completed the MoMo
            prompt, confirmation may still arrive — check My orders in a
            minute before paying again, so you are not charged twice. If you
            cancelled or the prompt failed, retry payment below for the same
            order.
          </div>)}
        {state === "failed" && (
          <div className="warn" role="alert">
            <strong>Payment not completed.</strong> No rider is searched until
            payment confirms, and this order is kept for you. Retry payment
            below — do not book a new delivery.
          </div>)}
        {state === "unknown" && (
          <div className="warn" role="alert">
            {error || "We could not match this return to one of your orders. " +
              "Open My orders to see the payment state of your latest booking."}
            {authNeeded && <> <Link to="/auth">Sign in to continue</Link></>}
          </div>)}
        {retryNote && <p className="hint" role="status">{retryNote}</p>}

        <div className="row">
          <Link className="btn" to="/orders">My orders</Link>
          {(state === "failed" || timedOut) && order && (
            <button className="btn amber" disabled={retrying} onClick={retryPayment}>
              {retrying ? "Opening checkout…" : "Retry payment"}</button>)}
          {(timedOut || state === "unknown") && !authNeeded && (
            <button className="btn ghost" onClick={() => void check(0)}>
              Check again</button>)}
        </div>
      </section>
    </main>
  );
}
