"use strict";

// Flagged players: waiver targets saved on this browser's profile (see /league-store.js
// and app/api/flags.py). Exposes `window.Flags`:
//   load()              the Set of flagged ids (one request per page, shared by every caller)
//   has(id)             whether a player is flagged (after load)
//   note(id)            the player's private note, or ""
//   button(player)      a Flag/Flagged toggle; every toggle for the same player stays in sync
//   noteEditor(player)  the note with an Add/Edit note form; hidden while unflagged
//   noteLine(player)    the note as read-only text; hidden while there's none
//   onChange(fn)        runs after a flag or note changes here or in another tab
// A note editor fires a bubbling "flag-note-close" event when its form closes.
// Notes are always inserted as text, never as HTML.
// Needs /league-store.js and /player-search.js first.

window.Flags = (() => {
  const Store = window.LeagueStore;
  const { el } = window.PlayerUI;
  const SVG_NS = "http://www.w3.org/2000/svg";

  const MAX_NOTE = 200; // as app/models/flags.py
  let ids = new Set(); // most recently flagged first
  let notes = new Map(); // player id -> note
  let request = null;
  let loads = 0; // numbers each load, so only the newest one's answer is used
  let saves = 0; // counts finished saves, so a load sent before one finished isn't used
  let reloadAfterSaves = false;
  const listeners = new Set();
  const buttons = new Map(); // player id -> Set of toggles on the page
  const noteViews = new Map(); // player id -> Set of note editors and lines on the page
  const closers = new WeakMap(); // note editor -> closes its form
  let editors = 0; // numbers each note editor's input, for its label
  const saving = new Set(); // player ids with a save on its way

  // While a save is on its way the server's list may not have it yet, so a fresh load waits
  // until every save has finished (see oneAtATime), rather than undoing the change on screen.
  // An answer to a load sent before a save finished may predate it too, so it's not used:
  // another load goes out instead.
  function load({ fresh = false } = {}) {
    if (request && !fresh) return request;
    if (fresh && saving.size) {
      reloadAfterSaves = true;
      return request || Promise.resolve(ids);
    }
    const mine = ++loads;
    const savesBefore = saves;
    const pending = Store.flags.list().then((list) => {
      if (mine !== loads) return ids;
      if (saving.size) {
        reloadAfterSaves = true;
      } else if (saves !== savesBefore) {
        return load({ fresh: true });
      } else {
        ids = new Set(list.map((f) => f.player_id));
        notes = new Map(list.filter((f) => f.note).map((f) => [f.player_id, f.note]));
        syncAll();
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
  const note = (id) => notes.get(id) || "";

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
    for (const [views, update] of [[buttons, sync], [noteViews, syncNote]]) {
      for (const [id, set] of views) {
        for (const view of set) {
          if (!view.isConnected) set.delete(view);
          else update(view, id);
        }
        if (!set.size) views.delete(id);
      }
    }
  }

  function track(views, id, view) {
    if (!views.has(id)) views.set(id, new Set());
    views.get(id).add(view);
  }

  // `compact`: icon only (the label stays for screen readers), for dense rows.
  function button(player, { compact = false } = {}) {
    const toggle = el("button", `flag-toggle${compact ? " is-compact" : ""}`);
    toggle.type = "button";
    toggle.dataset.flag = player.id;
    toggle.setAttribute("aria-label", `Flag ${player.name}`);
    toggle.append(icon(), el("span", compact ? "flag-label visually-hidden" : "flag-label"));
    track(buttons, player.id, toggle);
    sync(toggle, player.id);
    toggle.addEventListener("click", () => toggleFlag(player, toggle));
    return toggle;
  }

  // ---------- Notes ----------

  // A note view shows the note (as text). An editor adds an Add/Edit note button that opens a
  // one-line form, and is hidden while the player isn't flagged; a line is hidden while there's
  // no note. Syncing leaves an open form's input alone, so typing isn't lost when another
  // change arrives, unless the player was unflagged: then the form closes with the editor.
  function syncNote(view, id) {
    const text = note(id);
    view.querySelector(".flag-note-text").textContent = text;
    if (view.classList.contains("is-line")) {
      view.hidden = !text;
      return;
    }
    view.hidden = !ids.has(id);
    view.querySelector(".flag-note-shown").hidden = !text;
    view.querySelector(".flag-note-edit").textContent = text ? "Edit note" : "Add note";
    if (view.hidden) closers.get(view)?.({ refocus: false });
  }

  function noteLine(player) {
    const line = el("p", "flag-note is-line");
    line.dataset.note = player.id;
    line.append(el("span", "visually-hidden", "Your note: "), el("span", "flag-note-text"));
    track(noteViews, player.id, line);
    syncNote(line, player.id);
    return line;
  }

  function noteEditor(player) {
    const view = el("div", "flag-note");
    view.dataset.note = player.id;
    const text = el("span", "flag-note-text");
    const shown = el("p", "flag-note-shown");
    shown.append(el("span", "visually-hidden", "Your note: "), text);
    const edit = el("button", "flag-note-edit");
    edit.type = "button";

    const form = el("form", "flag-note-form");
    form.hidden = true;
    const inputId = `flag-note-${++editors}`;
    const label = el("label", "visually-hidden", `Note on ${player.name}`);
    label.htmlFor = inputId;
    const input = el("input", "team-name-input flag-note-input");
    input.id = inputId;
    input.maxLength = MAX_NOTE;
    input.autocomplete = "off";
    input.placeholder = "Why you flagged them";
    const save = el("button", "btn btn-small", "Save");
    save.type = "submit";
    const cancel = el("button", "btn btn-quiet btn-small", "Cancel");
    cancel.type = "button";
    const error = el("p", "form-error flag-note-error");
    error.setAttribute("role", "status");
    form.append(label, input, save, cancel, error);
    view.append(shown, edit, form);

    // Closes the form (if open). Fires "flag-note-close" so a page that held off redrawing
    // while it was open can catch up.
    const close = ({ refocus = true } = {}) => {
      if (form.hidden) return;
      form.hidden = true;
      edit.hidden = false;
      error.textContent = "";
      if (refocus) edit.focus();
      view.dispatchEvent(new CustomEvent("flag-note-close", { bubbles: true }));
    };
    closers.set(view, close);
    edit.addEventListener("click", () => {
      input.value = note(player.id);
      form.hidden = false;
      edit.hidden = true;
      input.focus();
    });
    cancel.addEventListener("click", () => close());
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      close();
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      save.disabled = true;
      error.textContent = "";
      const failure = await saveNote(player, input.value);
      save.disabled = false;
      if (failure) error.textContent = failure.message;
      else close();
    });

    track(noteViews, player.id, view);
    syncNote(view, player.id);
    return view;
  }

  // Saves a player's note ("" clears it). Resolves to the error when it failed, or null.
  function saveNote(player, text) {
    return oneAtATime(player, async () => {
      let list;
      try {
        list = await Store.flags.setNote(player.id, text.trim());
      } catch (error) {
        return error; // the editor shows it (its own status line), so it isn't announced twice
      }
      const saved = list.find((f) => f.player_id === player.id);
      if (!ids.has(player.id)) ids = new Set([player.id, ...ids]);
      if (saved && saved.note) notes.set(player.id, saved.note);
      else notes.delete(player.id);
      syncAll();
      announce(saved && saved.note ? `Note on ${player.name} saved.` : `Note on ${player.name} cleared.`);
      notify();
      return null;
    }, new Error("Wait for the last change to this player to save."));
  }

  // ---------- Saving ----------

  // One save per player at a time: a second click while the first is on its way would race
  // it (the earlier PUT's answer could undo a later DELETE on the page), so it gets `busy`.
  async function oneAtATime(player, work, busy = null) {
    if (saving.has(player.id)) return busy;
    saving.add(player.id);
    try {
      return await work();
    } finally {
      saves += 1;
      saving.delete(player.id);
      if (!saving.size && reloadAfterSaves) {
        reloadAfterSaves = false;
        load({ fresh: true }).then(notify, () => {});
      }
    }
  }

  // Flags or unflags a player. `toggle` is the button that was pressed, if any. Resolves to
  // the error when the save failed (the change is put back), or null.
  function toggleFlag(player, toggle = null) {
    return oneAtATime(player, () => saveFlag(player, toggle));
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
    if (wasOn) {
      notes.delete(player.id); // unflagging deletes the note on the server too
      syncAll();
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

  return {
    load, has, note, button, noteEditor, noteLine, onChange,
    toggle: (player) => toggleFlag(player), ids: () => ids, MAX_NOTE,
  };
})();
