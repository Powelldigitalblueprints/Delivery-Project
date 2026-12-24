import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// F1: plain Vite build. The PWA manifest + service worker are hand-written
// static files in public/ (no plugin, no binary assets) so the offline shell
// stays auditable and push-files friendly. Route-level code splitting is F2+.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
