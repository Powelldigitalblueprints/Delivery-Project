import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

// Mobile QA (~390px) regression guards: compact sticky header,
// one-row scrollable rider/merchant tab bars, tables that scroll
// instead of crushing, sticky bars clearing the bottom nav.
describe("mobile QA layout guards", () => {
  const css = readFileSync(new URL("../brand.css", import.meta.url), "utf8");
  const rider = readFileSync(new URL("../pages/RiderPage.tsx", import.meta.url), "utf8");
  const merchant = readFileSync(new URL("../pages/MerchantPage.tsx", import.meta.url), "utf8");
  const mapCss = readFileSync(
    new URL("../components/map/map.css", import.meta.url), "utf8");

  it("header stays one row on mobile (tagline hidden, nav scrolls)", () => {
    expect(css).toContain(".topbar{flex-wrap:nowrap;align-items:center");
    expect(css).toContain(".topbar .tagline{display:none}");
    expect(css).toContain("html{scroll-padding-top:68px}");
  });

  it("rider and merchant tabs use the one-row scrollable tabbar", () => {
    expect(rider).toContain('className="row tabbar" aria-label="Rider sections"');
    expect(merchant).toContain("tabbar\" aria-label=\"Merchant sections\"");
    expect(css).toContain(".tabbar{flex-wrap:nowrap;overflow-x:auto");
    expect(css).toContain(".tabbar .tabbtn{flex:0 0 auto;white-space:nowrap;margin:0}");
  });

  it("tables scroll horizontally instead of crushing columns", () => {
    expect(css).toContain(".wrap table{display:block;max-width:100%;overflow-x:auto");
    expect(css).toContain(".wrap td,.wrap th{min-width:6.5rem");
    expect(css).toContain(".wrap .admin-table-wrap table{display:table;min-width:34rem}");
  });

  it("sticky price bar and page bottom clear the bottom nav + safe area", () => {
    expect(css).toContain(
      ".sticky-price{bottom:calc(68px + env(safe-area-inset-bottom))}");
    expect(css).toContain(
      "body{padding-bottom:calc(76px + env(safe-area-inset-bottom))}");
  });

  it("maps form their own stacking context under the sticky header", () => {
    expect(mapCss).toContain(".yp-map-shell{position:relative;z-index:0;");
    expect(css).toContain(".admin-map{position:relative;z-index:0}");
  });
});
