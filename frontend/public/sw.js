/* YenkoPa offline shell + Web Push.
 * Caches ONLY the app shell (HTML/manifest/icons + same-origin GET assets).
 * Never caches API responses, tracking tokens, OTPs or order data:
 * booking and tracking require the network and must fail honestly offline.
 * Push payloads carry title/body/url/tag only (no phones, addresses,
 * codes); tapping a notification opens that same-site path.
 */
const CACHE = "yenkopa-shell-v3";
const SHELL = ["/", "/index.html", "/manifest.webmanifest", "/icons/icon.svg", "/icons/maskable.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return; // API / tiles: network only
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/t/")) return;

  if (request.mode === "navigate") {
    // Network first for pages, cached shell when offline (SPA fallback).
    event.respondWith(fetch(request).catch(() => caches.match("/index.html")));
    return;
  }
  // Static assets: cache first, refresh in background.
  event.respondWith(
    caches.match(request).then((hit) => {
      const network = fetch(request).then((res) => {
        if (res.ok) caches.open(CACHE).then((c) => c.put(request, res.clone()));
        return res;
      }).catch(() => hit);
      return hit || network;
    }),
  );
});

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = {}; }
  const title = typeof data.title === "string" && data.title
    ? data.title : "YenkoPa";
  const body = typeof data.body === "string" ? data.body : "";
  const url = typeof data.url === "string"
    && data.url.startsWith("/") && !data.url.startsWith("//")
    ? data.url : "/";
  const tag = typeof data.tag === "string" && data.tag ? data.tag : "yenkopa";
  event.waitUntil(self.registration.showNotification(title, {
    body,
    tag,
    icon: "/icons/icon.svg",
    badge: "/icons/icon.svg",
    // Rider offers expire in 25s: keep the alert up until tapped/dismissed.
    requireInteraction: data.event_type === "RIDER_OFFER",
    data: { url },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = event.notification.data && event.notification.data.url
    ? event.notification.data.url : "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true })
      .then((clients) => {
        for (const client of clients) {
          if (new URL(client.url).origin === self.location.origin
              && "focus" in client) {
            if ("navigate" in client) client.navigate(url);
            return client.focus();
          }
        }
        return self.clients.openWindow(url);
      }),
  );
});

self.addEventListener("pushsubscriptionchange", (event) => {
  // Browser rotated the subscription. Re-subscribe with the same key;
  // the app re-saves it to the backend on next open (the SW holds no
  // auth token, so it cannot call the signed-in API itself).
  const options = event.oldSubscription && event.oldSubscription.options;
  if (!options || !options.applicationServerKey) return;
  event.waitUntil(
    self.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: options.applicationServerKey,
    }).catch(() => { /* next opt-in tap repairs it */ }),
  );
});
