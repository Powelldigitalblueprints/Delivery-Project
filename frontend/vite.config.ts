import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Plain Vite build. The PWA manifest + service worker are hand-written
// static files in public/ (no plugin, no binary assets) so the offline shell
// stays auditable and push-files friendly. F2: booking/tracking routes and
// the Leaflet map are lazy chunks (React.lazy), keeping the initial bundle
// lean — Leaflet + its CSS load only when a map screen opens.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
