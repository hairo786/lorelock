/**
 * LoreLock Studio v1.5 — Offline Mobile PWA Service Worker
 *
 * Caching strategy:
 *   - Static app shell (/, /index.html, /manifest.json, /icon.svg, /styles/*.css, /js/*.js):
 *     Precached on install + Stale-While-Revalidate on fetch.
 *   - API requests (/api/*):
 *     Network-First (never returns stale data while online; falls back to cache when offline).
 *   - SSE / WebSocket / Streaming routes (/stream, /events, /ws/):
 *     Bypassed untouched.
 */

const CACHE_PREFIX = "lorelock-shell-";
const CACHE_VERSION = `${CACHE_PREFIX}v1.6.0`;
const API_CACHE_VERSION = "lorelock-api-v1.6.0";

const APP_SHELL_URLS = [
  "/",
  "/index.html",
  "/manifest.json",
  "/icon.svg",
  "/styles/theme.css",
  "/styles/components.css",
  "/styles/simple.css",
  "/styles/reader.css",
  "/js/app.js",
  "/js/api.js",
  "/js/state.js",
  "/js/offline_store.js",
  "/js/command_palette.js",
  "/js/audiobook_modal.js",
  "/js/views/simple.js",
  "/js/views/reader.js",
  "/js/views/reader/format.js",
  "/js/views/reader/tts_player.js",
  "/js/views/reader/collab_panel.js",
  "/js/views/reader/selection_actions.js",
  "/js/crdt.js",
  "/js/views/bible.js",
];

function isStaticAssetPath(pathname) {
  if (
    pathname === "/" ||
    pathname === "/index.html" ||
    pathname === "/manifest.json" ||
    pathname === "/icon.svg"
  ) {
    return true;
  }
  return pathname.startsWith("/styles/") || pathname.startsWith("/js/");
}

function isBypassPath(pathname) {
  return (
    pathname === "/sw.js" ||
    pathname.startsWith("/api/ws/") ||
    pathname.startsWith("/api/collab/events") ||
    pathname.endsWith("/stream")
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_VERSION)
      .then((cache) =>
        Promise.allSettled(
          APP_SHELL_URLS.map((url) =>
            fetch(url, { cache: "no-cache" }).then((res) => {
              if (res && res.ok) {
                return cache.put(url, res);
              }
              return undefined;
            })
          )
        )
      )
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter(
              (key) =>
                (key.startsWith(CACHE_PREFIX) && key !== CACHE_VERSION) ||
                (key.startsWith("lorelock-api-") && key !== API_CACHE_VERSION)
            )
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

async function handleApiNetworkFirst(request) {
  try {
    const networkResponse = await fetch(request);
    if (networkResponse && networkResponse.ok && request.method === "GET") {
      const url = new URL(request.url);
      // Cache safe read-only metadata endpoints for offline fallback
      if (
        url.pathname === "/api/dashboard" ||
        url.pathname === "/api/books" ||
        url.pathname.includes("/chapters") ||
        url.pathname.includes("/bible/glossary-tooltips")
      ) {
        const clone = networkResponse.clone();
        caches
          .open(API_CACHE_VERSION)
          .then((cache) => cache.put(request, clone))
          .catch(() => {});
      }
    }
    return networkResponse;
  } catch {
    let url = null;
    try {
      url = new URL(request.url);
    } catch {
      url = null;
    }
    if (!url || url.pathname !== "/api/health") {
      const cached = await caches.match(request);
      if (cached) {
        return cached;
      }
    }
    return new Response(
      JSON.stringify({
        error: "Offline — unable to reach LoreLock server.",
        offline: true,
      }),
      {
        status: 503,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      }
    );
  }
}

async function handleStaticStaleWhileRevalidate(event, request) {
  const cache = await caches.open(CACHE_VERSION);
  const cached = await cache.match(request);

  const networkPromise = fetch(request)
    .then((response) => {
      if (response && response.ok) {
        return cache
          .put(request, response.clone())
          .then(() => response)
          .catch(() => response);
      }
      return response;
    })
    .catch(() => null);

  if (event && typeof event.waitUntil === "function") {
    event.waitUntil(networkPromise);
  }

  if (cached) {
    return cached;
  }

  const networkRes = await networkPromise;
  if (networkRes) {
    return networkRes;
  }

  if (request.mode === "navigate") {
    const fallback = await cache.match("/index.html");
    if (fallback) return fallback;
  }

  return new Response("Offline", { status: 503, statusText: "Offline" });
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  let url;
  try {
    url = new URL(request.url);
  } catch {
    return;
  }

  if (url.origin !== self.location.origin) return;
  if (isBypassPath(url.pathname)) return;

  if (url.pathname.startsWith("/api/")) {
    event.respondWith(handleApiNetworkFirst(request));
    return;
  }

  if (isStaticAssetPath(url.pathname) || request.mode === "navigate") {
    event.respondWith(handleStaticStaleWhileRevalidate(event, request));
  }
});
