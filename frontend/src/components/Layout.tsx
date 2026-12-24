import { Link, NavLink, Outlet } from "react-router-dom";
import { API_MODE } from "../api";

export default function Layout() {
  return (
    <>
      <header className="topbar">
        <div>
          <Link className="brand" to="/">Yenko<span>Pa</span></Link>
          <div className="tagline">let's go well. Pay at the door.</div>
        </div>
        <nav className="nav" aria-label="Main">
          <NavLink to="/book">Book</NavLink>
          <NavLink to="/orders">My orders</NavLink>
          <NavLink to="/auth">Sign in</NavLink>
          <NavLink to="/rider">Rider</NavLink>
          <NavLink to="/admin">Admin</NavLink>
        </nav>
      </header>
      {API_MODE === "mock" && (
        <div className="mock-banner" role="status">
          SAMPLE MODE — demo data only. No real booking, SMS or payment will happen.
        </div>
      )}
      <Outlet />
      <footer className="footer">
        YenkoPa pilot: Osu – Cantonments – Labadi – Airport Residential.
        Price you see is the price — no surge. Included cover up to GH₵250.
      </footer>
    </>
  );
}
