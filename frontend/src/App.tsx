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

function HomePage() {
  return (
    <main className="wrap">
      <div className="hero">
        <h1>YenkoPa — let's go well. Pay at the door.</h1>
        <p>Same-day courier across Osu, Cantonments, Labadi and Airport Residential.
          Book in about a minute, recipient tracks by SMS link, and payment happens
          at the door — cash or MoMo — confirmed by a 4-digit PIN.</p>
        <p><Link className="btn amber" to="/book">Book a delivery</Link></p>
      </div>
      <div className="grid three">
        <section className="card"><h3>Honest price</h3>
          <p>GH₵10 base + GH₵2/km, minimum GH₵16. No surge — price you see is the price.</p></section>
        <section className="card"><h3>Pay at the door</h3>
          <p>Cash (GH₵2 handling fee, goods to GH₵500) or MoMo (goods to GH₵2,000).
            PIN confirms the right person received it.</p></section>
        <section className="card"><h3>Cover included</h3>
          <p>Up to GH₵250 included cover; optional protection to GH₵2,000 declared value.</p></section>
      </div>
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
        <Route path="/rider" element={<RiderPage />} />
        <Route path="/admin" element={<Suspense fallback={<main className="wrap"><p className="hint">Loading admin…</p></main>}><AdminPage /></Suspense>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
