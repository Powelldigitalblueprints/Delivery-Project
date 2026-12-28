import { createLiveApi } from "./client";
import { createMockApi } from "./mock";
import type { YenkoPaApi } from "./types";

/**
 * Mode selection is FAIL-CLOSED and visible in the UI banner:
 * - dev server + VITE_USE_MOCKS=true (explicit opt-in) -> sample data
 * - everything else (production build, var missing, any other value)
 *   -> live backend at VITE_API_BASE_URL
 * A production build can therefore never ship SAMPLE mocks because a
 * hosting env var was forgotten. This expression is inlined (mirrors
 * shouldUseMocks in lib/trust.ts) so Vite dead-code-eliminates the
 * mock module from production bundles.
 */
const useMocks = import.meta.env.DEV && import.meta.env.VITE_USE_MOCKS === "true";
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

export const api: YenkoPaApi = useMocks ? createMockApi() : createLiveApi(baseUrl);
export const API_MODE = api.mode;
/** REST base (includes /api/v1); tracking WebSocket URL derives from it. */
export const API_BASE_URL = baseUrl;
export { ApiError, clearSession, getAccessToken, getRefreshToken, hasSession, setAccessToken, setTokens } from "./client";
export type * from "./types";
