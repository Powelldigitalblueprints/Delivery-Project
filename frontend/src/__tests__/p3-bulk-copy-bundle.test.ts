import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

// P3: homepage bulk copy must match the live merchant bulk-quotes
// feature (PR #68: approved merchants, up to 20 quotes, quotes only —
// nothing is bulk-booked), and heavy role pages stay code-split.
describe("homepage bulk copy + route code splitting", () => {
  const app = readFileSync(new URL("../App.tsx", import.meta.url), "utf8");

  it("does not underclaim bulk quotes as coming soon", () => {
    expect(app).not.toContain("Bulk tools are coming soon");
    expect(app).toContain("Approved merchants");
    expect(app).toContain("up to 20 deliveries at once with bulk quotes");
    expect(app).toContain("quotes only, each delivery is still booked one at a time");
  });

  it("lazy-loads heavy pages behind Suspense fallbacks", () => {
    for (const page of ["BookPage", "AdminPage", "RiderPage", "MerchantPage"]) {
      expect(app).toContain(`const ${page} = lazy(() => import("./pages/${page}"))`);
    }
    expect(app).not.toContain('import RiderPage from "./pages/RiderPage"');
    expect(app).not.toContain('import MerchantPage from "./pages/MerchantPage"');
    expect(app).toContain("Loading rider workspace");
    expect(app).toContain("Loading business workspace");
  });
});
