/**
 * Live tracking transport (F2).
 *
 * Backend contract (verified in repo, slice 6):
 *   WS  /api/v1/deliveries/{task_id}/track?share_token=…   (recipient)
 *   WS  /api/v1/deliveries/{task_id}/track                 (sender/rider,
 *        bearer auth — but browser WebSocket cannot set Authorization
 *        headers, so sender WS needs a backend auth tweak; see README gap)
 *   GET /api/v1/track/{token}                              (polling fallback)
 * Socket messages: { type: "snapshot" | "status_changed" |
 *   "rider_location" | "eta_updated", data: RecipientTrackingResponse }.
 * Server pushes only on change (5 s DB poll) and closes 4404 when the
 * share link is revoked/unknown, normally at terminal status.
 *
 * Contract gap: RecipientTrackingResponse carries no task_id, so the
 * recipient page cannot open the socket from the share token alone yet.
 * The UI therefore polls (10 s) and only upgrades to WS if a future
 * response includes task_id. Polling remains the always-on fallback.
 */
import type { RecipientTrackingResponse } from "../api/types";

export type TrackingSocketEventType =
  "snapshot" | "status_changed" | "rider_location" | "eta_updated";

export interface TrackingSocketMessage {
  type: TrackingSocketEventType;
  data: RecipientTrackingResponse;
}

/** ws(s) URL for the tracking socket, derived from the REST base URL. */
export function trackingSocketUrl(
  apiBaseUrl: string, taskId: string, shareToken?: string | null,
): string {
  const base = apiBaseUrl.replace(/\/$/, "");
  const wsBase = base.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
  const url = `${wsBase}/deliveries/${encodeURIComponent(taskId)}/track`;
  return shareToken ? `${url}?share_token=${encodeURIComponent(shareToken)}` : url;
}

/** Parse one socket frame; null for anything that is not a tracking update. */
export function parseTrackingMessage(raw: unknown): TrackingSocketMessage | null {
  let body: unknown = raw;
  if (typeof raw === "string") {
    try { body = JSON.parse(raw); } catch { return null; }
  }
  if (!body || typeof body !== "object") return null;
  const { type, data } = body as { type?: unknown; data?: unknown };
  const types = ["snapshot", "status_changed", "rider_location", "eta_updated"];
  if (typeof type !== "string" || !types.includes(type)) return null;
  if (!data || typeof data !== "object") return null;
  const d = data as Partial<RecipientTrackingResponse>;
  if (typeof d.status !== "string" || typeof d.reference !== "string") return null;
  return { type: type as TrackingSocketEventType, data: d as RecipientTrackingResponse };
}

export interface TrackingSocketHandlers {
  onUpdate: (msg: TrackingSocketMessage) => void;
  onClose?: (code: number) => void;
  onError?: () => void;
}

/** Thin WebSocket wrapper; returns a close function. No auto-reconnect —
 *  the caller falls back to polling and may retry on its own schedule. */
export function openTrackingSocket(
  url: string, handlers: TrackingSocketHandlers,
  WebSocketImpl: typeof WebSocket = WebSocket,
): () => void {
  const ws = new WebSocketImpl(url);
  ws.onmessage = (event) => {
    const msg = parseTrackingMessage(event.data);
    if (msg) handlers.onUpdate(msg);
  };
  ws.onclose = (event) => handlers.onClose?.(event.code);
  ws.onerror = () => handlers.onError?.();
  return () => { try { ws.close(); } catch { /* already closed */ } };
}
