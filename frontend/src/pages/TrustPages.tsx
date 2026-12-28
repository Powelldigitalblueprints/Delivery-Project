import { Link } from "react-router-dom";
import { PRICING, ghs } from "../lib/pricing";
import { supportContact, telHref, whatsappHref } from "../lib/trust";
import { PILOT_ZONE_NAME } from "../lib/geofence";

/**
 * Trust pages (P1 PR-D): Support / Terms / Privacy / Refunds & cover.
 *
 * Every price, limit and policy below is taken from the code that
 * already enforces it (lib/pricing.ts mirrors the backend; cancel/wait
 * fees, COD caps, declared-value cover and the 3-business-day claim
 * window are backend-enforced). No contact detail, support hour,
 * refund timing or legal entity is invented: support channels come
 * from VITE_SUPPORT_* config and are absent until Abdul supplies them.
 * Abdul must approve this legal text before merge (flagged in the PR).
 */

const UPDATED = "Last updated: December 2026";

function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="wrap trust-page">
      <h1>{title}</h1>
      <p className="hint">{UPDATED} · YENKOPA Accra pilot ({PILOT_ZONE_NAME}).</p>
      {children}
      <nav className="trust-nav" aria-label="Trust pages">
        <Link to="/support">Support</Link>
        <Link to="/terms">Terms</Link>
        <Link to="/privacy">Privacy</Link>
        <Link to="/refund">Refunds &amp; cover</Link>
      </nav>
    </main>
  );
}

export function SupportPage() {
  const contact = supportContact({
    VITE_SUPPORT_PHONE: import.meta.env.VITE_SUPPORT_PHONE,
    VITE_SUPPORT_WHATSAPP: import.meta.env.VITE_SUPPORT_WHATSAPP,
    VITE_SUPPORT_EMAIL: import.meta.env.VITE_SUPPORT_EMAIL,
  });
  return (
    <Shell title="Support">
      <section className="card">
        <h2>Help with a delivery</h2>
        <ul>
          <li><Link to="/orders">My orders</Link> — live tracking, pickup code and
            delivery PIN reissue for orders you sent.</li>
          <li>Recipients track with the SMS tracking link and confirm handover
            with the 4-digit delivery PIN — only give the PIN when the parcel
            is in hand.</li>
          <li>Something lost or damaged? See <Link to="/refund">Refunds &amp;
            cover</Link> — claims need photo evidence and must be filed within
            3 business days of delivery or return.</li>
          <li>Need to cancel? You can cancel before pickup; once a rider is en
            route a {ghs(PRICING.cancelFeeEnRoutePesewas)} cancellation fee
            applies (see <Link to="/terms">Terms</Link>).</li>
        </ul>
      </section>
      <section className="card">
        <h2>Contact us</h2>
        {contact.configured ? (
          <ul className="support-channels">
            {contact.phone && (
              <li>Call: <a href={telHref(contact.phone)}>{contact.phone}</a></li>)}
            {contact.whatsapp && (
              <li>WhatsApp: <a href={whatsappHref(contact.whatsapp)}
                target="_blank" rel="noreferrer">{contact.whatsapp}</a></li>)}
            {contact.email && (
              <li>Email: <a href={`mailto:${contact.email}`}>{contact.email}</a></li>)}
          </ul>
        ) : (
          <p>Our support contact details are being set up. In the meantime,
            sign in to see your orders, tracking and delivery codes — most
            delivery questions are answered there. Please keep your order
            reference ready for when contact channels open.</p>
        )}
      </section>
    </Shell>
  );
}

export function TermsPage() {
  return (
    <Shell title="Terms of service">
      <section className="card">
        <h2>The service</h2>
        <p>YENKOPA is a same-city courier service currently running as an
          Accra pilot ({PILOT_ZONE_NAME}). Availability and payment options
          are confirmed during booking; a booking is only confirmed once you
          accept the exact quote shown before confirming.</p>
        <h2>Pricing</h2>
        <ul>
          <li>Delivery fee: base {ghs(PRICING.baseFarePesewas)} +{" "}
            {ghs(PRICING.perKmPesewas)} per km, minimum{" "}
            {ghs(PRICING.minimumFarePesewas)}. No surge pricing — the price
            you confirm is the price for that delivery.</li>
          <li>Quotes are time-limited; if a quote expires, request a new one
            before confirming.</li>
          <li>Cash on delivery carries a {ghs(PRICING.codCashFeePesewas)}{" "}
            cash-handling fee. For MoMo on delivery the sender bears the 3.5%
            payment fee, deducted from the sender payout; the recipient pays
            the exact total shown.</li>
        </ul>
        <h2>Payment at the door</h2>
        <ul>
          <li>Cash on delivery: goods up to {ghs(PRICING.codCashMaxPesewas)}{" "}
            per order.</li>
          <li>MoMo on delivery: goods up to {ghs(PRICING.codMomoMaxPesewas)}{" "}
            per order.</li>
          <li>Prepaid MoMo: the sender prepays the delivery fee and rider
            search starts after payment confirms.</li>
        </ul>
        <h2>Pickup and handover codes</h2>
        <p>Pickup is confirmed with the sender's pickup code and delivery with
          the recipient's 4-digit delivery PIN, on every payment method
          including cash. Only share the delivery PIN when the parcel is in
          hand. Codes can be reissued from the order page if lost.</p>
        <h2>Cancellation, waiting and returns</h2>
        <ul>
          <li>Cancelling before a rider is assigned is free. Once a rider is
            en route to pickup, a {ghs(PRICING.cancelFeeEnRoutePesewas)}{" "}
            cancellation fee applies. Orders cannot be cancelled after
            pickup — request a return instead.</li>
          <li>Waiting: the first {PRICING.waitFreeMinutes} minutes are free,
            then {ghs(PRICING.waitPerMinutePesewas)} per minute, capped at{" "}
            {ghs(PRICING.waitCapPesewas)}.</li>
          <li>Return fare uses the same formula as the delivery fee, capped
            at the original fee.</li>
        </ul>
        <h2>What you may send</h2>
        <p>By booking you confirm the parcel contains no prohibited items: no
          letters or documents for others, alcohol, medication, or dangerous
          or illegal goods. Parcels are limited to 15 kg. Declare the value
          honestly — cover is based on the declared value (see{" "}
          <Link to="/refund">Refunds &amp; cover</Link>).</p>
        <h2>Declared-value cover</h2>
        <p>Every delivery includes cover up to{" "}
          {ghs(PRICING.includedCoverPesewas)} of declared value. Declared
          value over {ghs(PRICING.maxDeclaredPesewas)} requires optional
          protection (3% of declared value, minimum{" "}
          {ghs(PRICING.protectionMinPesewas)}), which covers the full declared
          value up to {ghs(PRICING.protectedMaxDeclaredPesewas)}.</p>
      </section>
    </Shell>
  );
}

export function PrivacyPage() {
  return (
    <Shell title="Privacy policy">
      <section className="card">
        <h2>What we collect</h2>
        <ul>
          <li>Account details: your phone number (your account sign-in, verified
            by SMS code) and name.</li>
          <li>Delivery details: sender and recipient names and phone numbers,
            pickup and dropoff addresses, landmarks, optional GhanaPost GPS
            code, map pins, package description, weight and declared value.</li>
          <li>Delivery progress: order status, rider location during an active
            delivery, pickup/delivery code events, and proof-of-delivery
            information where provided.</li>
          <li>Payment records: amounts, payment method and payment references.
            MoMo payments are processed by our payment provider on their
            secure checkout — we do not ask for your MoMo PIN.</li>
          <li>Rider and merchant applications: the documents and details
            submitted for review.</li>
        </ul>
        <h2>How we use it</h2>
        <p>To book, dispatch, track and complete deliveries; to send SMS
          tracking links and sign-in codes; to collect cash-on-delivery
          amounts and pay out senders and riders; to handle claims, refunds
          and support; and to keep the service safe (for example, code
          attempt limits and audit records of admin actions).</p>
        <h2>Who sees it</h2>
        <ul>
          <li>The assigned rider sees the pickup/dropoff details needed for
            that delivery.</li>
          <li>The recipient sees tracking for their delivery via their SMS
            link.</li>
          <li>Our SMS and payment providers receive only what they need to
            send messages and process payments.</li>
          <li>We do not sell your personal data.</li>
        </ul>
        <h2>Your choices</h2>
        <p>Keep your delivery PIN private until handover, and only share
          tracking links with people who need them. To ask about the data we
          hold on you, contact us via the <Link to="/support">Support</Link>{" "}
          page.</p>
      </section>
    </Shell>
  );
}

export function RefundPage() {
  return (
    <Shell title="Refunds & cover">
      <section className="card">
        <h2>Prepaid deliveries</h2>
        <ul>
          <li>If we cannot find a rider for a prepaid order, the prepaid amount
            held for that order is refunded automatically.</li>
          <li>If you cancel before pickup, any prepaid remainder is refunded
            after any cancellation fee that applies (free before a rider is
            assigned; {ghs(PRICING.cancelFeeEnRoutePesewas)} once a rider is
            en route).</li>
          <li>Refunds never exceed the amount still held for the order; fees
            already charged and earlier refunds are respected. Refund timing
            depends on the payment provider and your MoMo network.</li>
        </ul>
        <h2>Cash and MoMo on delivery</h2>
        <p>For pay-at-the-door orders there is no prepaid delivery fee to
          refund. If goods money was collected for a delivery that did not
          complete as agreed, contact us via{" "}
          <Link to="/support">Support</Link> with your order reference.</p>
        <h2>Lost or damaged parcels — declared-value cover</h2>
        <ul>
          <li>Included cover: up to {ghs(PRICING.includedCoverPesewas)} of the
            declared value on every delivery.</li>
          <li>Optional protection: 3% of declared value (minimum{" "}
            {ghs(PRICING.protectionMinPesewas)}), covering the full declared
            value up to {ghs(PRICING.protectedMaxDeclaredPesewas)}. Declared
            value over {ghs(PRICING.maxDeclaredPesewas)} requires protection.</li>
          <li>An approved claim can also include a refund of the delivery fee,
            up to the fee paid.</li>
          <li>Claims are for loss or damage, need photo evidence, and must be
            filed within 3 business days of delivery or return. Cover is
            capped at the declared value — undeclared value is not covered.</li>
        </ul>
      </section>
    </Shell>
  );
}

export function NotFoundPage() {
  return (
    <main className="wrap trust-page">
      <h1>Page not found</h1>
      <p>That page does not exist. Check the link, or head back home.</p>
      <p className="row">
        <Link className="btn" to="/">Home</Link>
        <Link className="btn ghost" to="/book">Book a delivery</Link>
        <Link className="btn ghost" to="/support">Support</Link>
      </p>
    </main>
  );
}
