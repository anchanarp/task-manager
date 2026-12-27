/* Flow 2.0 Service Worker — caches public shell & mascots only; never caches private API data. */
"use strict";

var CACHE_VERSION = "flow-static-v4";
var OFFLINE_URL = "/offline";

var PRECACHE_URLS = [
  OFFLINE_URL,
  "/static/manifest.json",
  "/static/css/base.css",
  "/static/css/auth.css",
  "/static/css/dashboard.css",
  "/static/js/theme-init.js",
  "/static/js/theme.js",
  "/static/js/dashboard.js",
  "/static/js/pwa.js",
  "/static/icons/lucide-sprite.svg",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/images/hero_girl.png",
  "/static/images/sidebar_cat.png",
  "/static/images/focus_cat.png",
  "/static/images/empty_cat.png",
  "/static/images/avatar_default.png",
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_VERSION).then(function (cache) {
      return cache.addAll(PRECACHE_URLS);
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys
          .filter(function (key) { return key !== CACHE_VERSION; })
          .map(function (key) { return caches.delete(key); })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;

  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never cache private API data or auth/health endpoints.
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/health" ||
    url.pathname === "/logout"
  ) {
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(function () {
        return caches.match(OFFLINE_URL);
      })
    );
    return;
  }

  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.json") {
    event.respondWith(
      caches.match(req).then(function (cached) {
        if (cached) return cached;
        return fetch(req).then(function (response) {
          if (response && response.status === 200 && response.type === "basic") {
            var copy = response.clone();
            caches.open(CACHE_VERSION).then(function (cache) {
              cache.put(req, copy);
            });
          }
          return response;
        });
      })
    );
  }
});
