import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import {
  distanceSourceLabel, etaSourceLabel, isRoutedSource, OSRM_ATTRIBUTION,
} from "../lib/geo";

// D8 routing labels: routed road values and straight-line estimates
// must never read the same, and routed values carry attribution.
describe("routing/ETA source labels", () => {
  it("labels routed vs straight-line distinctly", () => {
    expect(distanceSourceLabel("OSRM_ROAD")).toBe("road route");
    expect(distanceSourceLabel("HAVERSINE_ROAD_FACTOR"))
      .toBe("straight-line estimate");
    expect(etaSourceLabel("OSRM_ROAD")).toBe("road-route ETA");
    expect(etaSourceLabel("STRAIGHT_LINE_ESTIMATE"))
      .toBe("straight-line ETA estimate");
    expect(isRoutedSource("OSRM_ROAD")).toBe(true);
    expect(isRoutedSource("HAVERSINE_ROAD_FACTOR")).toBe(false);
    expect(OSRM_ATTRIBUTION).toContain("OpenStreetMap");
  });

  it("booking/tracking surfaces label the estimate and quote source", () => {
    const book = readFileSync(new URL("../pages/BookPage.tsx", import.meta.url), "utf8");
    const pin = readFileSync(
      new URL("../components/PinDropPanel.tsx", import.meta.url), "utf8");
    const track = readFileSync(
      new URL("../pages/TrackingPage.tsx", import.meta.url), "utf8");
    expect(pin).toContain("straight-line estimate");
    expect(pin).not.toContain("by road (est.)");
    expect(book).toContain("distanceSourceLabel(quote.distance_source)");
    expect(book).toContain("Unavailable — straight-line distance estimate");
    expect(track).toContain("etaSourceLabel(data.eta_source)");
    expect(track).toContain("OSRM_ATTRIBUTION");
  });
});
