/* YenkoPa offline shell (F2: map tiles are cross-origin, network only).
 * Caches ONLY the app shell (HTML/manifest/icons + same-origin GET assets).
 * Never caches API responses, tracking tokens, OTPs or order data:
 * booking and tracking require the network and must fail honestly offline.
 */
const CACHE = "yenkopa-shell-v2";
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
