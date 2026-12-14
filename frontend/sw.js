"use strict";

// Service worker: makes the site installable and keeps it usable offline.
// Everything is network first, so a deploy shows up on the next visit with no cache to bump:
// pages, scripts, and styles come from the network when it answers and are saved as they
// arrive; when it doesn't, the saved copy is served and the page is told (it shows an
// offline banner with when the data was saved). Only public, read-only data is saved:
// anything tied to a profile (leagues, flags, saved searches, waivers) or a live draft always goes to
// the network.

const CACHE = "fcc-v3";
const MAX_DATA = 60; // saved API answers kept; the oldest go first
const TIMEOUT_MS = 4000; // with a saved copy to fall back on, don't wait longer for the network
const SHELL = [
  "/", "/start-sit/", "/week/", "/injuries/", "/waivers/", "/tiers/", "/finder/", "/flagged/", "/defense/",
  "/draft/", "/team/", "/profile/", "/player/", "/compare/", "/404.html",
  "/styles.css", "/vendor/lenis.css", "/vendor/gsap.min.js", "/vendor/lenis.min.js",
  "/theme-boot.js", "/theme.js", "/backdrop.js", "/motion.js", "/player-search.js", "/league-store.js",
  "/flags.js", "/saved-searches.js", "/share-card.js", "/pwa.js", "/app.js", "/start-sit/start-sit.js", "/week/week.js",
  "/injuries/injuries.js", "/waivers/waivers.js", "/tiers/tiers.js", "/finder/finder.js", "/flagged/flagged.js",
  "/defense/defense.js", "/draft/draft.js", "/team/team.js", "/team/import.js", "/profile/profile.js", "/player/player.js",
  "/compare/compare.js",
  "/manifest.webmanifest", "/icons/icon.svg", "/icons/icon-192.png",
];
// Public GET endpoints whose last answer is worth showing offline.
const PUBLIC_DATA = ["/players", "/tags", "/tiers", "/injuries", "/meta", "/defenses", "/defenses/week"];
// Never saved: profile data and live connections.
// (/waivers is the page too, which is saved: its API calls carry X-Profile-Key, which is enough.)
const PRIVATE = ["/leagues", "/flags", "/searches", "/draft/live", "/start-sit/lineup"];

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
// Data is saved for these exact paths only (any query): not /players/{id}/profile and the like.
const isData = (path) => PUBLIC_DATA.includes(path);

function saveable(request, url) {
  if (request.method !== "GET" || url.origin !== self.location.origin) return false;
  if (request.headers.has("X-Profile-Key") || startsWithAny(url.pathname, PRIVATE)) return false;
  if (request.mode === "navigate") return true;
  if (isData(url.pathname)) return true;
  return /\.(?:js|css|png|svg|webmanifest|html)$/.test(url.pathname);
}

async function tellPage(clientId, message) {
  const client = clientId ? await self.clients.get(clientId) : null;
  client?.postMessage(message);
}

// Pages are saved under their path alone (/player/, not /player/?id=...): the query only picks
// what the page loads, and one copy per path keeps the cache small.
function keyFor(request) {
  if (request.mode !== "navigate") return request;
  const url = new URL(request.url);
  return url.origin + url.pathname;
}

// Keep at most MAX_DATA saved API answers.
async function trim(cache) {
  const data = (await cache.keys()).filter((r) => isData(new URL(r.url).pathname));
  for (const old of data.slice(0, Math.max(0, data.length - MAX_DATA))) await cache.delete(old);
}

async function networkFirst(event) {
  const { request } = event;
  const clientId = event.resultingClientId || event.clientId;
  const cache = await caches.open(CACHE);
  const key = keyFor(request);
  const saved = await cache.match(key);
  const useSaved = () => {
    tellPage(clientId, { type: "offline-copy", savedAt: saved.headers.get("Date") });
    return saved;
  };
  const network = (async () => {
    const response = await fetch(request);
    if (response.ok && response.type === "basic") {
      await cache.put(key, response.clone());
      if (isData(new URL(request.url).pathname)) await trim(cache);
    }
    return response;
  })();
  // The network keeps going (and updates the saved copy) even if the timeout wins.
  event.waitUntil(network.catch(() => {}));
  try {
    const response = await (saved
      ? Promise.race([network, new Promise((resolve) => setTimeout(() => resolve(null), TIMEOUT_MS))])
      : network);
    if (!response) return useSaved(); // a slow connection: show the saved copy now
    // The server answered but couldn't serve it (overloaded, rate limited): the saved copy is
    // more useful than the error.
    if ((response.status >= 500 || response.status === 429) && saved) return useSaved();
    if (response.ok) tellPage(clientId, { type: "fresh" });
    return response;
  } catch (error) {
    if (saved) return useSaved();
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
