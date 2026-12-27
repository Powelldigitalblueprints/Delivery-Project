import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { hasAdminAccess, visibleWorkspaces } from "../lib/workspace";

// Phase 6 QA regression guards.
describe("role permissions", () => {
  it("admin workspace only for admin permissions, not any permission or bare role", () => {
    expect(hasAdminAccess(["deliveries.ops"])).toBe(true);
    expect(hasAdminAccess(["money.refund"])).toBe(true);
    expect(hasAdminAccess(["profile.edit"])).toBe(false);
    expect(hasAdminAccess([])).toBe(false);
    expect(visibleWorkspaces(["admin"], [])).not.toContain("admin");
    expect(visibleWorkspaces(["ops"], ["claims.review"])).toContain("admin");
    expect(visibleWorkspaces(["rider", "merchant"], [])).toEqual(
      ["customer", "rider", "merchant"]);
  });
});

describe("accessibility guards", () => {
  const css = readFileSync(new URL("../brand.css", import.meta.url), "utf8");
  const layout = readFileSync(new URL("../components/Layout.tsx", import.meta.url), "utf8");
  it("muted text colour meets AA on sand", () => {
    expect(css).toContain("--yk-muted: #5c6a63");
  });
  it("nav/tab touch targets are at least 48px", () => {
    expect(css).toContain(".tabbtn{min-height:48px}");
    expect(css).toContain(".workspace-bar a{display:inline-flex;align-items:center;min-height:48px}");
  });
  it("skip link targets main content", () => {
    expect(layout).toContain('href="#main-content"');
    expect(layout).toContain('id="main-content"');
  });
});
