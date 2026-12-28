import { createLiveApi } from "./client";
import { createMockApi } from "./mock";
import type { YenkoPaApi } from "./types";

/**
 * Mode selection is explicit and visible in the UI banner:
 * - VITE_USE_MOCKS=true  -> sample data (default in dev/preview)
 * - VITE_USE_MOCKS=false -> live backend at VITE_API_BASE_URL
 */
const useMocks = (import.meta.env.VITE_USE_MOCKS ?? "true") !== "false";
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

export const api: YenkoPaApi = useMocks ? createMockApi() : createLiveApi(baseUrl);
export const API_MODE = api.mode;
/** REST base (includes /api/v1); tracking WebSocket URL derives from it. */
export const API_BASE_URL = baseUrl;
export { ApiError, clearSession, getAccessToken, getRefreshToken, hasSession, setAccessToken, setTokens } from "./client";
export type * from "./types";
