import { useEffect, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api, ApiError, hasSession } from "../api";
import { hasAdminAccess } from "../lib/workspace";

type AccessState = "checking" | "allowed" | "denied" | "unavailable";

// Backend admin endpoints are permission-based with no implicit admin-role
// shortcut, so the route gate matches: any admin permission opens the shell
// (each endpoint still enforces its own permission).

export default function AdminRoute({ children }: { children: ReactNode }) {
  const location = useLocation();
  const [access, setAccess] = useState<AccessState>("checking");

  useEffect(() => {
    let active = true;
    if (!hasSession()) {
      setAccess("denied");
      return () => { active = false; };
    }

    setAccess("checking");
    api.me().then((user) => {
      if (!active) return;
      setAccess(hasAdminAccess(user.permissions ?? []) ? "allowed" : "denied");
    }).catch((e) => {
      if (!active) return;
      // Session really ended (refresh already tried): sign in again.
      setAccess(e instanceof ApiError && e.status === 401
        ? "denied" : "unavailable");
    });

    return () => { active = false; };
  }, [location.key]);

  if (access === "checking") {
    return <main className="wrap"><p className="hint" role="status">Verifying administrator access…</p></main>;
  }
  if (access === "denied") {
    return <Navigate to="/auth" replace state={{ from: location.pathname }} />;
  }
  if (access === "unavailable") {
    return <main className="wrap"><section className="card">
      <h1>Administrator access could not be verified</h1>
      <p className="hint">The account permissions service is unavailable. The Admin dashboard remains closed. Please try again.</p>
    </section></main>;
  }
  return <>{children}</>;
}
