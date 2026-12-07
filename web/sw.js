// Service worker template. scripts/build_web.py fills in the cache name and the
// asset list. Every page and module is served from one cache generation, so the
// running code always matches its baked app-version.js. A new worker installs
// in the background and takes over only when the page sends SKIP_WAITING, which
// the updater does when the app is idle.
const CACHE_NAME = "lc150-tpms-v1.1-offline-b1-b70c93da0ecf067f";
const CACHE_PREFIX = "lc150-tpms-";
const ASSETS = [
  "./app-version.js",
  "./app.js",
  "./assets/icon-192.png",
  "./assets/icon-512.png",
  "./assets/lc150_2015.svg",
  "./assets/motocross.svg",
  "./assets/sedan.svg",
  "./assets/trailer.svg",
  "./bench/stage5.html",
  "./ble-client.js",
  "./index.html",
  "./manifest.json",
  "./protocol.js",
  "./state.js",
  "./ui-model.js",
  "./updater.js",
  "./version.json",
  "./",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)));
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  // The updater compares the published version with the running one, so
  // version metadata always comes from the network when it can.
  if (url.pathname.endsWith("/version.json") || url.pathname.endsWith("/asset-manifest.json")) {
    event.respondWith(
      fetch(event.request, { cache: "no-store" }).catch(() => caches.match(event.request))
    );
    return;
  }

  if (event.request.mode === "navigate") {
    event.respondWith(
      caches.open(CACHE_NAME)
        .then((cache) => cache.match(event.request, { ignoreSearch: true })
          .then((cached) => cached || cache.match("./index.html")))
        .then((cached) => cached || fetch(event.request))
    );
    return;
  }

  event.respondWith(
    caches.open(CACHE_NAME)
      .then((cache) => cache.match(event.request, { ignoreSearch: true }))
      .then((cached) => cached || fetch(event.request))
  );
});
