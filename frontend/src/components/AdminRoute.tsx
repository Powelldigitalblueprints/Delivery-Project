import { useEffect, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api, getAccessToken } from "../api";

type AccessState = "checking" | "allowed" | "denied" | "unavailable";

const ADMIN_ROLES = new Set(["admin", "super_admin"]);
const ADMIN_PERMISSIONS = new Set([
  "riders.review", "merchants.review", "deliveries.ops", "deliveries.audit",
  "claims.review", "claims.pay", "money.reconcile", "money.payout",
  "money.refund",
]);

export default function AdminRoute({ children }: { children: ReactNode }) {
  const location = useLocation();
  const [access, setAccess] = useState<AccessState>("checking");

  useEffect(() => {
    let active = true;
    const token = getAccessToken();
    if (!token) {
      setAccess("denied");
      return () => { active = false; };
    }

    setAccess("checking");
    api.me().then((user) => {
      if (!active) return;
      const hasAdminRole = user.roles.some((role) =>
        ADMIN_ROLES.has(role.toLowerCase()));
      const hasAdminPermission = user.permissions.some((permission) =>
        ADMIN_PERMISSIONS.has(permission));
      setAccess(hasAdminRole && hasAdminPermission ? "allowed" : "denied");
    }).catch(() => {
      if (active) setAccess("unavailable");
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
