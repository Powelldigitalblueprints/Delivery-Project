import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { hasSession } from "../api";

/**
 * Signed-in gate for the rider and merchant workspaces, matching the
 * /admin behaviour: signed-out visitors go to /auth (with the return
 * path preserved, so applicants land back on the application form
 * after registering) instead of seeing workspace internals and
 * auth-error banners. A stored refresh token counts as signed in —
 * the API client renews the access token on the next request.
 * Role/profile enforcement stays with the backend endpoints.
 */
export default function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation();
  if (!hasSession()) {
    return <Navigate to="/auth" replace
      state={{ from: `${location.pathname}${location.search}` }} />;
  }
  return <>{children}</>;
}
