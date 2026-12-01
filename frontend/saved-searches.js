"use strict";

// Saved Player finder searches on this browser's profile (see /league-store.js and
// app/api/searches.py). Exposes `window.SavedSearches`:
//   matches(filters, player, playerTags)  whether a player fits a search's filters; the finder
//                                         filters with it too, so counts here always agree
//   url(filters)                          the finder link that reopens a search
//   panel(options)                        the "Saved searches" list (see below)
// A search's `filters` are the finder's state: {tags, match, position, query}. Each search
// also keeps the players that matched when it was saved, so the list can say what's new.
// Needs /league-store.js and /player-search.js first.

window.SavedSearches = (() => {
  const Store = window.LeagueStore;
  const { el, matchesQuery } = window.PlayerUI;
  const MAX_PLAYERS = 1000; // as app/models/searches.py
  const MAX_NAME = 40;

  function matches(filters, player, playerTags) {
    if (filters.position && player.position !== filters.position) return false;
    if (filters.query && !matchesQuery(player, filters.query)) return false;
    if (!filters.tags.length) return true;
    const keys = new Set((playerTags[player.id] || []).map((t) => t.key));
    return filters.match === "any" ? filters.tags.some((k) => keys.has(k)) : filters.tags.every((k) => keys.has(k));
  }

  function url(filters) {
    const params = new URLSearchParams();
    if (filters.tags.length) params.set("tag", filters.tags.join(","));
    if (filters.position) params.set("pos", filters.position);
    if (filters.match === "any") params.set("match", "any");
    if (filters.query) params.set("q", filters.query);
    const query = params.toString();
    return query ? `/finder/?${query}` : "/finder/";
  }

  // Ids of the players matching `filters`, best projection first, at most MAX_PLAYERS.
  function matchingIds(filters, players, playerTags) {
    return [...players.values()].filter((p) => matches(filters, p, playerTags))
      .sort((a, b) => b.ros_projection - a.ros_projection)
      .slice(0, MAX_PLAYERS).map((p) => p.id);
  }

  const sameFilters = (a, b) => a.match === b.match && (a.position || null) === (b.position || null)
    && a.query === b.query && a.tags.length === b.tags.length && a.tags.every((t, i) => t === b.tags[i]);

  /**
   * The "Saved searches" list, drawn into `container`:
   *   players(), playerTags(), tagLabels()  the page's data: Map of players, /tags' players, key -> label
   *   current()   the finder's filters, to save (leave out where searches can't be saved here)
   *   editable    whether searches can be saved, renamed, and deleted here
   * Returns { render() } to redraw after the page's data or filters change.
   */
  function panel({ container, players, playerTags, tagLabels, current = null, editable = false }) {
    let searches = [];
    let max = 20;
    let failed = null;
    let saving = false; // the save form is open
    let renaming = null; // id of the search being renamed
    let form; // the save controls (editable panels only)
    let nameInput;
    let saveButton;

    const status = el("p", "section-note saved-searches-status");
    status.setAttribute("role", "status");
    const list = el("ul", "saved-searches-list");
    container.replaceChildren(list, status);
    if (editable) container.prepend(saveControls());

    function defaultName(filters) {
      const labels = tagLabels();
      const tags = filters.tags.map((k) => labels.get(k) || k);
      const parts = [filters.position, tags.join(filters.match === "any" ? " or " : " + "), filters.query]
        .filter(Boolean).join(" ");
      return (parts || "All players").slice(0, MAX_NAME);
    }

    // ---------- Saving ----------

    function saveControls() {
      const wrap = el("div", "saved-searches-save");
      saveButton = el("button", "btn btn-quiet btn-small", "Save this search");
      saveButton.type = "button";
      form = el("form", "saved-search-form");
      form.hidden = true;
      nameInput = el("input", "team-name-input");
      nameInput.id = "saved-search-name";
      nameInput.maxLength = MAX_NAME;
      nameInput.autocomplete = "off";
      nameInput.required = true;
      const label = el("label", "visually-hidden", "Name this search");
      label.htmlFor = nameInput.id;
      const submit = el("button", "btn btn-small", "Save");
      submit.type = "submit";
      const cancel = el("button", "btn btn-quiet btn-small", "Cancel");
      cancel.type = "button";
      form.append(label, nameInput, submit, cancel);
      wrap.append(saveButton, form);

      const close = () => {
        saving = false;
        form.hidden = true;
        saveButton.hidden = false;
        saveButton.focus();
      };
      saveButton.addEventListener("click", () => {
        saving = true;
        nameInput.value = defaultName(current());
        form.hidden = false;
        saveButton.hidden = true;
        nameInput.select();
        nameInput.focus();
      });
      cancel.addEventListener("click", close);
      nameInput.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          close();
        }
      });
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const filters = current();
        submit.disabled = true;
        try {
          const search = await Store.searches.create({
            name: nameInput.value, filters, players: matchingIds(filters, players(), playerTags()) });
          searches = [...searches, search];
          status.textContent = `Saved “${search.name}”.`;
          close();
        } catch (error) {
          status.textContent = `Couldn't save the search. ${error.message}`;
        } finally {
          submit.disabled = false;
        }
        draw();
      });
      return wrap;
    }

    // ---------- The list ----------

    function item(search) {
      const li = el("li", "saved-search");
      li.dataset.search = search.id;
      const known = tagLabels();
      // Tags no longer in the catalog are left out, as when the finder opens the link.
      const filters = { ...search.filters, tags: search.filters.tags.filter((k) => known.has(k)) };
      const now = matchingIds(filters, players(), playerTags());
      const before = new Set(search.players);
      const fresh = now.filter((id) => !before.has(id)).length;
      const isCurrent = current && sameFilters(filters, current());

      if (renaming === search.id) {
        li.append(renameForm(search));
      } else {
        const link = el("a", "saved-search-name", search.name);
        link.href = url(filters);
        if (isCurrent) link.setAttribute("aria-current", "true");
        li.append(link);
      }
      const counts = el("span", "saved-search-counts", `${now.length} ${now.length === 1 ? "match" : "matches"} now`);
      if (fresh) counts.append(" · ", el("strong", "saved-search-new", `${fresh} new since saved`));
      li.append(counts);

      if (editable && renaming !== search.id) {
        const actions = el("span", "saved-search-actions");
        if (fresh) actions.append(action("Mark seen", `Mark ${search.name}'s new players as seen`,
          () => update(search, { filters: search.filters, players: now }, `Marked “${search.name}” as seen.`)));
        actions.append(
          action("Rename", `Rename ${search.name}`, () => {
            renaming = search.id;
            draw();
            list.querySelector(`[data-search="${CSS.escape(search.id)}"] input`)?.focus();
          }),
          action("Delete", `Delete ${search.name}`, () => remove(search)));
        li.append(actions);
      }
      return li;
    }

    function action(text, label, onClick) {
      const button = el("button", "saved-search-action", text);
      button.type = "button";
      button.setAttribute("aria-label", label);
      button.addEventListener("click", onClick);
      return button;
    }

    function renameForm(search) {
      const rename = el("form", "saved-search-form");
      const input = el("input", "team-name-input");
      input.id = `rename-${search.id}`;
      input.maxLength = MAX_NAME;
      input.required = true;
      input.value = search.name;
      const label = el("label", "visually-hidden", `New name for ${search.name}`);
      label.htmlFor = input.id;
      const submit = el("button", "btn btn-small", "Save");
      submit.type = "submit";
      const cancel = el("button", "btn btn-quiet btn-small", "Cancel");
      cancel.type = "button";
      const close = () => {
        renaming = null;
        draw();
        list.querySelector(`[data-search="${CSS.escape(search.id)}"] .saved-search-name`)?.focus();
      };
      cancel.addEventListener("click", close);
      input.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          close();
        }
      });
      rename.addEventListener("submit", async (event) => {
        event.preventDefault();
        submit.disabled = true;
        if (await update(search, { name: input.value }, null)) close();
        else submit.disabled = false;
      });
      rename.append(label, input, submit, cancel);
      return rename;
    }

    async function update(search, change, message) {
      try {
        const saved = await Store.searches.update(search.id, change);
        searches = searches.map((s) => (s.id === saved.id ? saved : s));
        status.textContent = message || `Renamed to “${saved.name}”.`;
        draw();
        return true;
      } catch (error) {
        status.textContent = `Couldn't change “${search.name}”. ${error.message}`;
        return false;
      }
    }

    async function remove(search) {
      try {
        await Store.searches.remove(search.id);
      } catch (error) {
        status.textContent = `Couldn't delete “${search.name}”. ${error.message}`;
        return;
      }
      searches = searches.filter((s) => s.id !== search.id);
      status.textContent = `Deleted “${search.name}”.`;
      draw();
      (saveButton && !saveButton.hidden ? saveButton : container.closest("section")?.querySelector("h2"))?.focus();
    }

    function draw() {
      if (renaming && !searches.some((s) => s.id === renaming)) renaming = null;
      if (failed) {
        list.replaceChildren(el("li", "roster-empty", `Saved searches couldn't be loaded. ${failed.message}`));
      } else if (!searches.length) {
        list.replaceChildren(el("li", "roster-empty", editable
          ? "No saved searches yet. Pick some tags, then save the search to reopen it any week."
          : "No saved searches yet. Save one in the Player finder."));
        if (!editable) {
          const link = el("a", null, "Player finder");
          link.href = "/finder/";
          list.firstChild.replaceChildren("No saved searches yet. Save one in the ", link, ".");
        }
      } else {
        list.replaceChildren(...searches.map(item));
      }
      if (saveButton) {
        const full = searches.length >= max;
        saveButton.disabled = full || !!failed;
        saveButton.title = full ? `You can save up to ${max} searches. Delete one to save another.` : "";
      }
    }

    async function load() {
      try {
        ({ searches, max_searches: max } = await Store.searches.list());
        failed = null;
      } catch (error) {
        failed = error;
      }
      draw();
    }

    // Another tab saved, renamed, or deleted one (or switched profiles).
    Store.onChange(() => {
      if (!saving && !renaming) load();
    });
    load();
    return { render: draw };
  }

  return { matches, url, panel };
})();
