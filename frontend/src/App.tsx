import { Suspense, lazy } from "react";
import { Link, Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import AuthPage from "./pages/AuthPage";
// Booking + tracking carry the lazy Leaflet map chunk; keep them out of
// the initial bundle so the home/auth shell stays lean (F2).
const BookPage = lazy(() => import("./pages/BookPage"));
const TrackingPage = lazy(() => import("./pages/TrackingPage"));
const SenderTrackingPage = lazy(() =>
  import("./pages/TrackingPage").then((m) => ({ default: m.SenderTrackingPage })));
import OrdersPage from "./pages/OrdersPage";
const AdminPage = lazy(() => import("./pages/AdminPage"));
import RiderPage from "./pages/RiderPage";
import MerchantPage from "./pages/MerchantPage";
import AdminRoute from "./components/AdminRoute";

function HomePage() {
  return (
    <main className="wrap wide home-shell">
      <section className="hero home-hero">
        <div>
          <span className="home-kicker">YENKOPA DELIVERY · ACCRA PILOT</span>
          <h1>Send it. Track it. Get it there.</h1>
          <p>Book a pickup in a few steps, share live delivery progress with the recipient, and confirm handover with a secure delivery PIN. Built around the way people give directions and receive parcels in Ghana.</p>
          <div className="home-actions">
            <Link className="btn amber" to="/book">Book a delivery</Link>
            <Link className="btn ghost" to="/orders">Track an order</Link>
          </div>
        </div>
        <div className="home-proof" aria-label="YENKOPA service features">
          <div className="home-proof-card"><strong>Clear delivery quotes</strong><span>Review the delivery cost before confirming.</span></div>
          <div className="home-proof-card"><strong>Live delivery updates</strong><span>Follow the rider and share progress with the recipient.</span></div>
          <div className="home-proof-card"><strong>Verified handover</strong><span>A delivery PIN helps confirm the parcel reached its recipient.</span></div>
          <div className="home-proof-card"><strong>Made for Ghana</strong><span>Use landmarks, area names and GhanaPost GPS details.</span></div>
        </div>
      </section>

      <section className="home-section">
        <div className="home-section-heading">
          <h2>Everything needed for a dependable delivery</h2>
          <p>A straightforward journey for the sender, useful tools for the rider, and visibility for the operations team.</p>
        </div>
        <div className="grid three">
          <article className="card home-feature">
            <div className="home-feature-icon" aria-hidden="true">⌖</div>
            <h3>Accurate pickup points</h3>
            <p>Choose a location on the map and add the address, area and landmark that help the rider find you.</p>
          </article>
          <article className="card home-feature">
            <div className="home-feature-icon" aria-hidden="true">₵</div>
            <h3>Know the cost first</h3>
            <p>Get a quote and review the payment arrangement before you confirm the delivery.</p>
          </article>
          <article className="card home-feature">
            <div className="home-feature-icon" aria-hidden="true">◎</div>
            <h3>Follow the delivery</h3>
            <p>Use the tracking link to see delivery progress and the latest available rider location.</p>
          </article>
        </div>
      </section>

      <section className="home-section">
        <div className="home-section-heading">
          <h2>How it works</h2>
          <p>Three clear steps from booking to handover.</p>
        </div>
        <div className="grid three">
          <article className="card home-step"><span className="home-step-number">1</span><div><h3>Enter the details</h3><p className="hint">Tell us where to collect the parcel, where it is going and who will receive it.</p></div></article>
          <article className="card home-step"><span className="home-step-number">2</span><div><h3>Review and confirm</h3><p className="hint">Check the quote and select an available payment method before placing the request.</p></div></article>
          <article className="card home-step"><span className="home-step-number">3</span><div><h3>Track the handover</h3><p className="hint">Follow the delivery and share the PIN with the rider only when the parcel is received.</p></div></article>
        </div>
      </section>

      <section className="home-cta">
        <div><h2>Ready to send a parcel?</h2><p>Start with the pickup and destination. You can review the quote before confirming.</p></div>
        <Link className="btn" to="/book">Start a delivery</Link>
      </section>
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        <Route path="/book" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading booking…</p></main>}>
            <BookPage /></Suspense>} />
        <Route path="/auth" element={<AuthPage />} />
        <Route path="/orders" element={<OrdersPage />} />
        <Route path="/orders/:orderId/track" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading tracking…</p></main>}>
            <SenderTrackingPage /></Suspense>} />
        <Route path="/t/:token" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading tracking…</p></main>}>
            <TrackingPage /></Suspense>} />
        <Route path="/merchant" element={<MerchantPage />} />
        <Route path="/rider" element={<RiderPage />} />
        <Route path="/admin" element={<AdminRoute><Suspense fallback={<main className="wrap"><p className="hint">Loading admin…</p></main>}><AdminPage /></Suspense></AdminRoute>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
