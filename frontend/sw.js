"use strict";

// Service worker: makes the site installable and keeps it usable offline.
// Everything is network first, so a deploy shows up on the next visit with no cache to bump:
// pages, scripts, and styles come from the network when it answers and are saved as they
// arrive; when it doesn't, the saved copy is served and the page is told (it shows an
// offline banner with when the data was saved). Only public, read-only data is saved:
// anything tied to a profile (leagues, flags) or a live draft always goes to the network.

const CACHE = "fcc-v2";
const SHELL = [
  "/", "/start-sit/", "/week/", "/injuries/", "/tiers/", "/finder/", "/flagged/", "/defense/",
  "/draft/", "/team/", "/profile/", "/player/", "/404.html",
  "/styles.css", "/vendor/lenis.css", "/vendor/gsap.min.js", "/vendor/lenis.min.js",
  "/theme-boot.js", "/theme.js", "/backdrop.js", "/motion.js", "/player-search.js", "/league-store.js",
  "/flags.js", "/share-card.js", "/pwa.js", "/app.js", "/start-sit/start-sit.js", "/week/week.js",
  "/injuries/injuries.js", "/tiers/tiers.js", "/finder/finder.js", "/flagged/flagged.js",
  "/defense/defense.js", "/draft/draft.js", "/team/team.js", "/profile/profile.js", "/player/player.js",
  "/manifest.webmanifest", "/icons/icon.svg", "/icons/icon-192.png",
];
// Public GET endpoints whose last answer is worth showing offline.
const PUBLIC_DATA = ["/players", "/tags", "/tiers", "/injuries", "/meta", "/defenses"];
// Never saved: profile data and live connections.
const PRIVATE = ["/leagues", "/flags", "/draft/live", "/start-sit/lineup"];

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    // One missing file shouldn't stop the install.
    await Promise.all(SHELL.map((url) => cache.add(url).catch(() => {})));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

const startsWithAny = (path, prefixes) => prefixes.some((p) => path === p || path.startsWith(`${p}/`) || path.startsWith(`${p}?`));

function saveable(request, url) {
  if (request.method !== "GET" || url.origin !== self.location.origin) return false;
  if (request.headers.has("X-Profile-Key") || startsWithAny(url.pathname, PRIVATE)) return false;
  if (request.mode === "navigate") return true;
  if (startsWithAny(url.pathname, PUBLIC_DATA)) return true;
  return /\.(?:js|css|png|svg|webmanifest|html)$/.test(url.pathname);
}

async function tellPage(clientId, response) {
  const client = clientId ? await self.clients.get(clientId) : null;
  client?.postMessage({ type: "offline-copy", savedAt: response.headers.get("Date") });
}

async function networkFirst(event) {
  const { request } = event;
  const cache = await caches.open(CACHE);
  const savedCopy = async () => (await cache.match(request))
    || (request.mode === "navigate" ? cache.match(new URL(request.url).pathname) : null);
  try {
    const response = await fetch(request);
    if (response.ok && response.type === "basic") cache.put(request, response.clone());
    // The server answered but couldn't serve it (overloaded, rate limited): the saved copy is
    // more useful than the error.
    if (response.status >= 500 || response.status === 429) {
      const saved = await savedCopy();
      if (saved) {
        tellPage(event.resultingClientId || event.clientId, saved);
        return saved;
      }
    }
    return response;
  } catch (error) {
    const saved = await savedCopy();
    if (saved) {
      tellPage(event.resultingClientId || event.clientId, saved);
      return saved;
    }
    if (request.mode === "navigate") {
      return new Response(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        + "<title>Offline</title><body style='font-family:system-ui;padding:2rem'><h1>You're offline</h1>"
        + "<p>This page hasn't been saved for offline use yet. Reconnect and try again.</p>",
        { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
    }
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (!saveable(event.request, url)) return; // the browser handles it as usual
  event.respondWith(networkFirst(event));
});
