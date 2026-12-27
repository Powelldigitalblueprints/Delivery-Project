import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { bottomNav, visibleWorkspaces, workspaceForPath } from "../lib/workspace";
import { EmptyState, Icon, StatusBadge } from "../components/ui";

describe("workspace shells", () => {
  it("maps routes to workspaces", () => {
    expect(workspaceForPath("/book")).toBe("customer");
    expect(workspaceForPath("/rider")).toBe("rider");
    expect(workspaceForPath("/admin")).toBe("admin");
    expect(workspaceForPath("/merchant")).toBe("merchant");
  });
  it("bottom nav per workspace has labelled items", () => {
    for (const ws of ["customer", "rider", "merchant", "admin"] as const) {
      const items = bottomNav(ws);
      expect(items).toHaveLength(ws === "rider" || ws === "admin" ? 5 : 4);
      expect(items.every((i) => i.label && i.to.startsWith("/"))).toBe(true);
    }
    expect(bottomNav("customer")[1].to).toBe("/book");
  });
  it("workspace switcher follows roles/permissions", () => {
    expect(visibleWorkspaces([], [])).toEqual(["customer"]);
    expect(visibleWorkspaces(["rider"], [])).toContain("rider");
    expect(visibleWorkspaces([], ["deliveries.ops"])).toContain("admin");
  });
});

describe("shared UI", () => {
  it("status badge tones + humanised label", () => {
    expect(renderToString(createElement(StatusBadge, { status: "DELIVERED" }))).toContain("yk-badge-ok");
    expect(renderToString(createElement(StatusBadge, { status: "EXPIRED_NO_RIDER" }))).toContain("EXPIRED NO RIDER");
  });
  it("icon + empty state render", () => {
    expect(renderToString(createElement(Icon, { name: "home" }))).toContain("<svg");
    expect(renderToString(createElement(EmptyState, { title: "Nothing yet" }))).toContain("Nothing yet");
  });
});
