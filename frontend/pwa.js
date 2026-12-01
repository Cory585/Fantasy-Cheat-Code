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
    if (!savedAt) {
      show("You're offline. Anything you load now may not work until you reconnect.");
      return;
    }
    const when = new Date(savedAt);
    const time = Number.isNaN(when.getTime()) ? "earlier"
      : when.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
    show(navigator.onLine
      ? `Couldn't reach the server: showing data saved ${time}.`
      : `You're offline: showing data saved ${time}. It updates when you reconnect.`);
  }
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data?.type === "offline-copy") {
      savedAt = event.data.savedAt || savedAt || new Date().toUTCString();
    } else if (event.data?.type === "fresh") {
      savedAt = null; // the server is answering again
    } else {
      return;
    }
    update();
  });
  window.addEventListener("offline", update);
  window.addEventListener("online", () => {
    savedAt = null;
    update();
  });
  if (!navigator.onLine) update();
})();
