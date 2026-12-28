import { useCallback, useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, API_MODE, ApiError, clearSession, hasSession } from "../api";
import { AUTH_CHANGED_EVENT, formatAccountLabel, isSessionExpired } from "../lib/auth";
import { bottomNav, visibleWorkspaces, workspaceForPath, WORKSPACE_HOME, WORKSPACE_LABEL, type Workspace } from "../lib/workspace";
import { Icon } from "./ui";
import { pageTitleForPath, TRUST_LINKS } from "../lib/trust";

type AuthState =
  | { kind: "signed-out" }
  | { kind: "checking" }
  | { kind: "signed-in"; label: string; workspaces: Workspace[] };

export default function Layout() {
  const nav = useNavigate();
  const location = useLocation();
  const [auth, setAuth] = useState<AuthState>(() =>
    hasSession() ? { kind: "checking" } : { kind: "signed-out" });

  const refresh = useCallback(async () => {
    if (!hasSession()) { setAuth({ kind: "signed-out" }); return; }
    setAuth((prev) => prev.kind === "signed-in" ? prev : { kind: "checking" });
    try {
      // me() renews an expired access token from the refresh token
      // inside the API client, so a rotated token mid-flight is fine.
      const me = await api.me();
      if (!hasSession()) return; // signed out while checking
      setAuth({ kind: "signed-in", label: formatAccountLabel(me.phone_e164, me.display_name), workspaces: visibleWorkspaces(me.roles ?? [], me.permissions ?? []) });
    } catch (e) {
      if (e instanceof ApiError && isSessionExpired(e.status)) {
        clearSession();
        setAuth({ kind: "signed-out" });
      } else if (hasSession()) {
        setAuth({ kind: "signed-in", label: "Account", workspaces: ["customer"] });
      } else {
        setAuth({ kind: "signed-out" });
      }
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh, location.pathname]);
  useEffect(() => { document.title = pageTitleForPath(location.pathname); },
    [location.pathname]);
  useEffect(() => {
    const onChange = () => void refresh();
    window.addEventListener(AUTH_CHANGED_EVENT, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(AUTH_CHANGED_EVENT, onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [refresh]);

  async function signOut() {
    // Revokes the server session too; local tokens clear either way.
    try { await api.logout(); } catch { clearSession(); }
    setAuth({ kind: "signed-out" });
    nav("/auth");
  }

  return (
    <>
      <a className="skip-link" href="#main-content">Skip to content</a>
      <header className="topbar">
        <div>
          <Link className="brand" to="/">YENKO<span>PA</span></Link>
          <div className="tagline">Let's Get Moving.</div>
        </div>
        <nav className="nav" aria-label="Main">
          <NavLink to="/book">Book a delivery</NavLink>
          <NavLink to="/orders">My orders</NavLink>
          {auth.kind === "signed-out"
            ? <NavLink to="/auth">Sign in</NavLink>
            : <>
                <NavLink to="/orders" aria-label="Your account">
                  {auth.kind === "checking" ? "Account" : auth.label}
                </NavLink>
                <button type="button" className="nav-signout" onClick={() => void signOut()}>
                  Sign out
                </button>
              </>}
        </nav>
      </header>
      {API_MODE === "mock" && (
        <div className="mock-banner" role="status">
          SAMPLE MODE. Demo data only. No real booking, SMS or payment will happen.
        </div>
      )}
      {auth.kind === "signed-in" && auth.workspaces.length > 1 && (
        <div className="workspace-bar" aria-label="Workspace">
          <strong>{WORKSPACE_LABEL[workspaceForPath(location.pathname)]}</strong>
          {auth.workspaces.map((ws) => (
            <NavLink key={ws} to={WORKSPACE_HOME[ws]} className={ws === workspaceForPath(location.pathname) ? "active" : ""}>
              {WORKSPACE_LABEL[ws]}</NavLink>))}
        </div>
      )}
      <div id="main-content" tabIndex={-1}><Outlet /></div>
      <nav className="bottom-nav" aria-label="Primary">
        {bottomNav(workspaceForPath(location.pathname)).map((item) => (
          <NavLink key={item.label} to={item.to} end={item.to === "/"}>
            <Icon name={item.icon} size={21} /><span>{item.label}</span>
          </NavLink>))}
      </nav>
      <footer className="footer">
        <nav className="footer-links" aria-label="Trust and legal">
          {TRUST_LINKS.map((l) => <Link key={l.to} to={l.to}>{l.label}</Link>)}
        </nav>
        YENKOPA · Let&apos;s Get Moving. · Accra pilot service area. Delivery
        availability and payment options are confirmed during booking.
      </footer>
    </>
  );
}
