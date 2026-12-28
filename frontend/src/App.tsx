import { Suspense, lazy } from "react";
import { Link, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { useState } from "react";
import { PRESET_PLACES } from "./lib/geofence";
import { quickBookingPath } from "./lib/customer";
import { Icon } from "./components/ui";
import Layout from "./components/Layout";
import RequireAuth from "./components/RequireAuth";
import TrackEntryPage from "./pages/TrackEntryPage";
import AuthPage from "./pages/AuthPage";
// Booking + tracking carry the lazy Leaflet map chunk; keep them out of
// the initial bundle so the home/auth shell stays lean (F2).
const BookPage = lazy(() => import("./pages/BookPage"));
const TrackingPage = lazy(() => import("./pages/TrackingPage"));
const SenderTrackingPage = lazy(() =>
  import("./pages/TrackingPage").then((m) => ({ default: m.SenderTrackingPage })));
import OrdersPage from "./pages/OrdersPage";
import PaymentReturnPage from "./pages/PaymentReturnPage";
const AdminPage = lazy(() => import("./pages/AdminPage"));
// Rider and merchant are heavy role workspaces only opened by signed-in
// users; lazy-load them like admin/book so the public home/auth shell
// does not carry them in the initial bundle (P3 bundle split).
const RiderPage = lazy(() => import("./pages/RiderPage"));
const MerchantPage = lazy(() => import("./pages/MerchantPage"));
import AdminRoute from "./components/AdminRoute";
import { NotFoundPage, PrivacyPage, RefundPage, SupportPage, TermsPage } from "./pages/TrustPages";

function HomePage() {
  const nav = useNavigate();
  const [pickup, setPickup] = useState("Osu"); const [dropoff, setDropoff] = useState("Labadi");
  const [category, setCategory] = useState("PARCEL");
  const areas = PRESET_PLACES.map((x) => x.area);
  return (
    <main className="wrap wide home-shell">
      <section className="hero home-hero">
        <div>
          <span className="home-kicker">YENKOPA · LET'S GET MOVING.</span>
          <h1>Your Delivery. Your Way.</h1>
          <p>Send packages across your city with reliable riders, transparent pricing and real-time delivery updates.</p>
          <div className="trust-strip" aria-label="Why YENKOPA">
            <span>Pay at the door</span><span>PIN at the door</span><span>Cover included</span><span>No surge</span>
          </div>
          <div className="home-actions">
            <Link className="btn amber" to="/book">Send a Package</Link>
            <Link className="btn ghost" to="/track">Track a Delivery</Link>
          </div>
        </div>
        <form className="quick-book" aria-label="Quick booking"
          onSubmit={(e) => { e.preventDefault(); nav(quickBookingPath(pickup, dropoff, category)); }}>
          <h2>Get a delivery quote</h2>
          <label>Pickup location<select value={pickup} onChange={(e)=>setPickup(e.target.value)}>{areas.map(a=><option key={a}>{a}</option>)}</select></label>
          <label>Delivery destination<select value={dropoff} onChange={(e)=>setDropoff(e.target.value)}>{areas.map(a=><option key={a}>{a}</option>)}</select></label>
          <label>Package category<select value={category} onChange={(e)=>setCategory(e.target.value)}>
            <option value="PARCEL">Parcel</option><option value="CLOTHING">Clothing</option>
            <option value="ELECTRONICS">Electronics</option><option value="FRAGILE_GOODS">Fragile goods</option>
            <option value="OTHER">Other</option></select></label>
          <button className="btn" type="submit">Get Delivery Quote</button>
          <p className="hint">Exact price is shown before you confirm. Add address, landmark, GhanaPost GPS and map pin on the next screen.</p>
        </form>
      </section>

      <section className="home-section"><div className="home-section-heading"><h2>How YENKOPA Works</h2></div>
        <div className="grid three">
          {[["1","Book in two screens","Pickup, recipient and package, then review the exact quote and payment."],
            ["2","Rider collects","We match an available rider and share live progress with the recipient."],
            ["3","PIN confirms handover","The recipient gives the 4-digit PIN only when the parcel is in hand."]]
            .map(([n,t,d])=><article className="card home-step" key={n}><span className="home-step-number">{n}</span><div><h3>{t}</h3><p className="hint">{d}</p></div></article>)}
        </div></section>

      <section className="home-section"><div className="home-section-heading"><h2>Why Choose YENKOPA</h2>
        <p>Built for Ghana: landmarks, GhanaPost GPS, pay-at-the-door cash or MoMo, and included declared-value cover.</p></div>
        <div className="grid three">
          {[["pin","Accurate pickup points","Map pin plus address and landmark, so the rider finds you."],
            ["shield","Verified handover","Delivery PIN on every payment method, including cash."],
            ["box","Transparent pricing","Full breakdown before confirming. No surge pricing."]]
            .map(([i,t,d])=><article className="card home-feature" key={t}><div className="home-feature-icon"><Icon name={i}/></div><h3>{t}</h3><p>{d}</p></article>)}
        </div></section>

      <section className="home-section"><div className="home-section-heading"><h2>Delivery Services</h2>
        <p>Same-city parcel delivery in our Accra pilot areas, with cash on delivery, MoMo on delivery, or prepaid MoMo.</p></div>
        <div className="home-cta"><div><h2>Track Your Package</h2><p>Recipients get a tracking link by SMS — no account needed. Senders track live from My orders.</p></div>
          <Link className="btn" to="/track">Track a Delivery</Link></div></section>

      <section className="home-section"><div className="home-section-heading"><h2>Business Delivery Solutions</h2>
        <p>Sellers can send single deliveries today with COD collection. Approved merchants can also price up to 20 deliveries at once with bulk quotes in the business workspace — quotes only, each delivery is still booked one at a time.</p></div>
        <Link className="btn ghost" to="/merchant">Business workspace</Link></section>

      <section className="home-section"><div className="home-section-heading"><h2>Frequently Asked Questions</h2></div>
        {[["Can the recipient pay at the door?","Yes — cash or MoMo on delivery, within the limits shown at booking."],
          ["How is delivery confirmed?","With the recipient's 4-digit delivery PIN."],
          ["What if my parcel is valuable?","Declared-value cover is included, with optional protection shown at booking."]]
          .map(([q,a])=><details className="card faq" key={q}><summary>{q}</summary><p>{a}</p></details>)}
      </section>

      <section className="home-cta"><div><h2>Customer Support</h2><p>Need help with a delivery? Open your order for tracking and code reissue, or visit Support.</p></div>
        <Link className="btn" to="/support">Support</Link></section>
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
        <Route path="/book/payment-return" element={<PaymentReturnPage />} />
        <Route path="/payment-return" element={<PaymentReturnPage />} />
        <Route path="/auth" element={<AuthPage />} />
        <Route path="/orders" element={<OrdersPage />} />
        <Route path="/orders/:orderId/track" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading tracking…</p></main>}>
            <SenderTrackingPage /></Suspense>} />
        <Route path="/track" element={<TrackEntryPage />} />
        <Route path="/t/:token" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading tracking…</p></main>}>
            <TrackingPage /></Suspense>} />
        {/* Backend SMS links were built as /track/<token>: same view. */}
        <Route path="/track/:token" element={
          <Suspense fallback={<main className="wrap"><p className="hint">Loading tracking…</p></main>}>
            <TrackingPage /></Suspense>} />
        <Route path="/merchant" element={<RequireAuth><Suspense fallback={<main className="wrap"><p className="hint">Loading business workspace…</p></main>}><MerchantPage /></Suspense></RequireAuth>} />
        <Route path="/rider" element={<RequireAuth><Suspense fallback={<main className="wrap"><p className="hint">Loading rider workspace…</p></main>}><RiderPage /></Suspense></RequireAuth>} />
        <Route path="/admin" element={<AdminRoute><Suspense fallback={<main className="wrap"><p className="hint">Loading admin…</p></main>}><AdminPage /></Suspense></AdminRoute>} />
        <Route path="/support" element={<SupportPage />} />
        <Route path="/terms" element={<TermsPage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="/refund" element={<RefundPage />} />
        <Route path="/refunds" element={<Navigate to="/refund" replace />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
