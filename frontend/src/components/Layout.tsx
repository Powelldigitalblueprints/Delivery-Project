import { useCallback, useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, API_MODE, ApiError, getAccessToken, setAccessToken } from "../api";
import { AUTH_CHANGED_EVENT, formatAccountLabel, isSessionExpired } from "../lib/auth";

type AuthState =
  | { kind: "signed-out" }
  | { kind: "checking" }
  | { kind: "signed-in"; label: string };

export default function Layout() {
  const nav = useNavigate();
  const location = useLocation();
  const [auth, setAuth] = useState<AuthState>(() =>
    getAccessToken() ? { kind: "checking" } : { kind: "signed-out" });

  const refresh = useCallback(async () => {
    const tokenAtStart = getAccessToken();
    if (!tokenAtStart) { setAuth({ kind: "signed-out" }); return; }
    setAuth((prev) => prev.kind === "signed-in" ? prev : { kind: "checking" });
    try {
      const me = await api.me();
      if (getAccessToken() !== tokenAtStart) return; // signed out/switched mid-flight
      setAuth({ kind: "signed-in", label: formatAccountLabel(me.phone_e164, me.display_name) });
    } catch (e) {
      if (getAccessToken() !== tokenAtStart) return;
      if (e instanceof ApiError && isSessionExpired(e.status)) {
        setAccessToken(null); // also fires AUTH_CHANGED_EVENT
        setAuth({ kind: "signed-out" });
      } else {
        // Network / cold-start failure: token may still be valid, don't log out.
        setAuth({ kind: "signed-in", label: "Account" });
      }
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh, location.pathname]);
  useEffect(() => {
    const onChange = () => void refresh();
    window.addEventListener(AUTH_CHANGED_EVENT, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [refresh]);

  function signOut() {
    setAccessToken(null);
    setAuth({ kind: "signed-out" });
    nav("/auth");
  }

  return (
    <>
      <header className="topbar">
        <div>
          <Link className="brand" to="/">Yenko<span>Pa</span></Link>
          <div className="tagline">let's go well. Pay at the door.</div>
        </div>
        <nav className="nav" aria-label="Main">
          <NavLink to="/book">Book</NavLink>
          {auth.kind === "signed-out" && <NavLink to="/orders">My orders</NavLink>}
          {auth.kind === "signed-out"
            ? <NavLink to="/auth">Sign in</NavLink>
            : <>
                <NavLink to="/orders" aria-label="Your account">
                  {auth.kind === "checking" ? "Account" : auth.label}
                </NavLink>
                <button type="button" className="nav-signout" onClick={signOut}>
                  Sign out
                </button>
              </>}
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
