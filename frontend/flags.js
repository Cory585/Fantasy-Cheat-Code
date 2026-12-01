"use strict";

// Flagged players: waiver targets saved on this browser's profile (see /league-store.js
// and app/api/flags.py). Exposes `window.Flags`:
//   load()          the Set of flagged ids (one request per page, shared by every caller)
//   has(id)         whether a player is flagged (after load)
//   button(player)  a Flag/Flagged toggle; every toggle for the same player stays in sync
//   onChange(fn)    runs after a flag changes here or in another tab
// Needs /league-store.js and /player-search.js first.

window.Flags = (() => {
  const Store = window.LeagueStore;
  const { el } = window.PlayerUI;
  const SVG_NS = "http://www.w3.org/2000/svg";

  let ids = new Set(); // most recently flagged first
  let request = null;
  let loads = 0; // numbers each load, so only the newest one's answer is used
  let reloadAfterSaves = false;
  const listeners = new Set();
  const buttons = new Map(); // player id -> Set of toggles on the page
  const saving = new Set(); // player ids with a save on its way

  // While a save is on its way the server's list may not have it yet, so a fresh load waits
  // until every save has finished (see toggleFlag), rather than undoing the change on screen.
  function load({ fresh = false } = {}) {
    if (request && !fresh) return request;
    if (fresh && saving.size) {
      reloadAfterSaves = true;
      return request || Promise.resolve(ids);
    }
    const mine = ++loads;
    const pending = Store.flags.list().then((set) => {
      if (mine === loads && !saving.size) {
        ids = set;
        syncAll();
      } else if (saving.size) {
        reloadAfterSaves = true;
      }
      return ids;
    });
    pending.catch(() => {
      if (request === pending) request = null; // try again next call
    });
    request = pending;
    return pending;
  }

  const has = (id) => ids.has(id);

  function notify() {
    for (const fn of listeners) fn(ids);
  }

  function onChange(fn) {
    listeners.add(fn);
  }

  // Another tab flagged or unflagged someone (or switched profiles): reload, then tell the page.
  Store.onChange(() => {
    load({ fresh: true }).then(notify, () => {});
  });

  // The flag outline, filled when on (currentColor, so it follows the button's text color).
  function icon() {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("class", "flag-icon");
    const pole = document.createElementNS(SVG_NS, "path");
    pole.setAttribute("d", "M5 21V4");
    const cloth = document.createElementNS(SVG_NS, "path");
    cloth.setAttribute("class", "flag-cloth");
    cloth.setAttribute("d", "M5 4.5c2.5-1.5 5-1.5 7 0s4.5 1.5 7 0v9c-2.5 1.5-5 1.5-7 0s-4.5-1.5-7 0");
    svg.append(pole, cloth);
    return svg;
  }

  function sync(button, id) {
    const on = ids.has(id);
    button.setAttribute("aria-pressed", String(on));
    button.querySelector(".flag-label").textContent = on ? "Flagged" : "Flag";
    // A failed save's mark stays (with its reason) until the player's flag changes some other
    // way: from another button, the search, or another tab.
    if (button.classList.contains("has-error") && button.dataset.errorFor === String(on)) {
      button.title = button.dataset.error;
      return;
    }
    button.classList.remove("has-error");
    button.title = on ? "Flagged as a waiver target. Select to unflag." : "Flag as a waiver target";
  }

  function syncAll() {
    for (const [id, set] of buttons) {
      for (const button of set) {
        if (!button.isConnected) set.delete(button);
        else sync(button, id);
      }
      if (!set.size) buttons.delete(id);
    }
  }

  // `compact`: icon only (the label stays for screen readers), for dense rows.
  function button(player, { compact = false } = {}) {
    const toggle = el("button", `flag-toggle${compact ? " is-compact" : ""}`);
    toggle.type = "button";
    toggle.dataset.flag = player.id;
    toggle.setAttribute("aria-label", `Flag ${player.name}`);
    toggle.append(icon(), el("span", compact ? "flag-label visually-hidden" : "flag-label"));
    if (!buttons.has(player.id)) buttons.set(player.id, new Set());
    buttons.get(player.id).add(toggle);
    sync(toggle, player.id);
    toggle.addEventListener("click", () => toggleFlag(player, toggle));
    return toggle;
  }

  // Flags or unflags a player. `toggle` is the button that was pressed, if any. Resolves to
  // the error when the save failed (the change is put back), or null.
  async function toggleFlag(player, toggle = null) {
    // One save per player at a time: a second click while the first is on its way would race
    // it (the earlier PUT's answer could undo a later DELETE on the page), so it's ignored.
    if (saving.has(player.id)) return null;
    saving.add(player.id);
    try {
      return await saveFlag(player, toggle);
    } finally {
      saving.delete(player.id);
      if (!saving.size && reloadAfterSaves) {
        reloadAfterSaves = false;
        load({ fresh: true }).then(notify, () => {});
      }
    }
  }

  async function saveFlag(player, toggle) {
    const wasOn = ids.has(player.id);
    const place = [...ids].indexOf(player.id); // where an unflagged player goes back if that fails
    // Show the change at once (a new flag goes first: the list is most recent first), and put
    // it back if the save fails. Only this player changes: saves of other players may be on
    // their way, so the server's whole list (which may predate them) never replaces ours here.
    if (wasOn) {
      ids = new Set([...ids].filter((id) => id !== player.id));
    } else {
      ids = new Set([player.id, ...ids]);
    }
    if (toggle) {
      toggle.classList.remove("has-error");
      toggle.setAttribute("aria-busy", "true");
    }
    syncAll();
    let failure = null;
    try {
      if (wasOn) await Store.flags.remove(player.id);
      else await Store.flags.add(player.id);
    } catch (error) {
      failure = error;
      const order = [...ids].filter((id) => id !== player.id);
      if (wasOn) order.splice(Math.min(place, order.length), 0, player.id);
      ids = new Set(order);
    }
    toggle?.removeAttribute("aria-busy");
    if (failure && toggle) {
      // Say why next to the button too (its title), not just to screen readers.
      toggle.classList.add("has-error");
      toggle.dataset.error = failure.message;
      toggle.dataset.errorFor = String(wasOn);
    }
    syncAll();
    if (failure) {
      announce(`Couldn't ${wasOn ? "unflag" : "flag"} ${player.name}. ${failure.message}`);
      return failure;
    }
    announce(wasOn ? `${player.name} unflagged.` : `${player.name} flagged as a waiver target.`);
    notify();
    return null;
  }

  // One polite live region per page for flag results.
  let live = null;
  function announce(text) {
    if (!live) {
      live = el("p", "visually-hidden");
      live.setAttribute("role", "status");
      live.setAttribute("aria-live", "polite");
      document.body.append(live);
    }
    live.textContent = text;
  }

  return { load, has, button, toggle: (player) => toggleFlag(player), onChange, ids: () => ids };
})();
