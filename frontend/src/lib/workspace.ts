export type Workspace = "customer" | "rider" | "merchant" | "admin";
export interface NavItem { to: string; label: string; icon: string }
export function workspaceForPath(path: string): Workspace {
  if (path.startsWith("/rider")) return "rider";
  if (path.startsWith("/admin")) return "admin";
  if (path.startsWith("/merchant")) return "merchant";
  return "customer";
}
export const WORKSPACE_LABEL: Record<Workspace, string> = {
  customer: "Customer", rider: "Rider", merchant: "Merchant", admin: "Admin",
};
export function bottomNav(ws: Workspace): NavItem[] {
  switch (ws) {
    case "rider": return [
      { to: "/rider", label: "Dashboard", icon: "grid" },
      { to: "/rider?tab=offers", label: "Offers", icon: "box" },
      { to: "/rider?tab=active", label: "Active", icon: "bike" },
      { to: "/rider?tab=earnings", label: "Earnings", icon: "list" },
      { to: "/rider?tab=profile", label: "Profile", icon: "user" }];
    case "admin": return [
      { to: "/admin", label: "Overview", icon: "grid" },
      { to: "/admin?tab=live", label: "Live", icon: "pin" },
      { to: "/admin?tab=deliveries", label: "Deliveries", icon: "box" },
      { to: "/admin?tab=riders", label: "Riders", icon: "bike" },
      { to: "/admin?tab=finance", label: "Finance", icon: "list" }];
    case "merchant": return [
      { to: "/merchant", label: "Overview", icon: "grid" },
      { to: "/merchant?tab=deliveries", label: "Deliveries", icon: "box" },
      { to: "/book", label: "Send", icon: "pin" },
      { to: "/merchant?tab=branches", label: "Branches", icon: "list" },
      { to: "/merchant?tab=profile", label: "Profile", icon: "user" }];
    default: return [
      { to: "/", label: "Home", icon: "home" },
      { to: "/book", label: "Book", icon: "box" },
      { to: "/orders", label: "Orders", icon: "list" },
      { to: "/auth", label: "Account", icon: "user" }];
  }
}
/** Admin permissions enforced by backend endpoints (permission-based, no
 * implicit admin-role shortcut — a delegated ops role may hold one). */
export const ADMIN_PERMISSIONS = [
  "riders.review", "merchants.review", "deliveries.ops", "deliveries.audit",
  "claims.review", "claims.pay", "money.reconcile", "money.payout",
  "money.refund",
] as const;
export function hasAdminAccess(permissions: string[]): boolean {
  return permissions.some((p) => (ADMIN_PERMISSIONS as readonly string[]).includes(p));
}
/** Workspace switcher entries a signed-in user may see. Backend still enforces. */
export function visibleWorkspaces(roles: string[], permissions: string[]): Workspace[] {
  const out: Workspace[] = ["customer"];
  if (roles.includes("rider")) out.push("rider");
  if (roles.includes("merchant")) out.push("merchant");
  if (hasAdminAccess(permissions)) out.push("admin");
  return out;
}
export const WORKSPACE_HOME: Record<Workspace, string> = {
  customer: "/", rider: "/rider", merchant: "/merchant", admin: "/admin",
};
