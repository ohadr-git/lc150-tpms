// build: __BUILD__
importScripts("./version.js");

const CACHE_NAME = "tpms-" + APP_BUILD;
const CORE_ASSETS = [
  "./",
  "./index.html",
  "./version.js",
  "./core.js",
  "./manifest.json",
  "./assets/icon-192.png",
  "./assets/icon-512.png"
];

const OPTIONAL_ASSETS = [
  "./assets/lc150_2015.svg",
  "./assets/sedan.svg",
  "./assets/motocross.svg",
  "./assets/trailer.svg"
];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches.open(CACHE_NAME).then(async (cache) => {
      await cache.addAll(CORE_ASSETS);
      for (const file of OPTIONAL_ASSETS) {
        try {
          await cache.add(file);
        } catch (err) {
          console.warn("Optional asset skipped:", file);
        }
      }
    })
  );
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

function networkFirstWithTimeout(request, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        caches.match(request).then((cached) => resolve(cached || fetch(request)));
      }
    }, timeoutMs);

    fetch(request)
      .then((resp) => {
        clearTimeout(timer);
        if (resp && resp.ok) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
        }
        if (!settled) {
          settled = true;
          resolve(resp);
        }
      })
      .catch(() => {
        clearTimeout(timer);
        if (!settled) {
          settled = true;
          caches.match(request).then((cached) => resolve(cached));
        }
      });
  });
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  const isNav = e.request.mode === "navigate";
  const isVersion = url.pathname.endsWith("/version.js") || url.pathname === "version.js";
  if (isNav || isVersion) {
    e.respondWith(networkFirstWithTimeout(e.request, 3000));
    return;
  }
  e.respondWith(
    caches.match(e.request).then((cached) => cached || fetch(e.request))
  );
});
