"use strict";

// Registers the service worker (/sw.js) and shows a banner while the page is offline or is
// showing saved data. Loaded on every page; does nothing where service workers aren't
// supported.
(() => {
  if (!("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });

  let banner = null;
  let savedAt = null;
  function show(text) {
    if (!banner) {
      banner = document.createElement("p");
      banner.className = "offline-banner";
      banner.setAttribute("role", "status");
      document.body.prepend(banner);
    }
    banner.textContent = text;
    banner.hidden = false;
  }
  function update() {
    if (navigator.onLine && !savedAt) {
      if (banner) banner.hidden = true;
      return;
    }
    const when = savedAt ? new Date(savedAt) : null;
    const time = when && !Number.isNaN(when.getTime())
      ? when.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" }) : null;
    show(navigator.onLine
      ? `Couldn't reach the server: showing data saved ${time ? time : "earlier"}.`
      : `You're offline: showing data saved ${time ? time : "earlier"}. It updates when you reconnect.`);
  }
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data?.type !== "offline-copy") return;
    savedAt = event.data.savedAt || savedAt;
    update();
  });
  window.addEventListener("offline", update);
  window.addEventListener("online", () => {
    savedAt = null;
    update();
  });
  if (!navigator.onLine) update();
})();
