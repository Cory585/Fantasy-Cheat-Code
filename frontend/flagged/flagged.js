"use strict";

// Flagged players: the waiver targets saved on this profile (window.Flags), narrowed with the
// same tags as the player finder. Sorting by "Most tags" puts players with more of the
// chosen tags first (then by projection), so Any tag lists the best fits at the top. Each
// player is listed once, however many chosen tags they have. Each row has the player's private
// note (window.Flags.noteEditor), and the text filter matches names and notes. Filters live in
// the URL (?tag=slot,deep_threat&pos=WR&match=any&sort=proj&q=bye).

(() => {
  const { el, loadPlayers, avatar, profileUrl, getJson, errorBlock, noteDataStatus, createSearch, plural, normalize } = window.PlayerUI;
  const Flags = window.Flags;
  const Store = window.LeagueStore;
  const Saved = window.SavedSearches;
  const $ = (id) => document.getElementById(id);
  const els = {
    status: $("flagged-status"),
    search: $("flag-search"),
    results: $("flag-results"),
    pos: $("flagged-pos"),
    match: $("flagged-match"),
    sort: $("flagged-sort"),
    groups: $("tag-groups"),
    clear: $("flagged-clear"),
    filter: $("flagged-filter"),
    note: $("results-note"),
    list: $("flagged-list"),
  };
  const CATEGORIES = [
    ["role", "Role"],
    ["usage", "Usage"],
    ["trend", "Trend"],
    ["status", "Status"],
  ];
  const SORTS = ["tags", "proj", "recent"];
  const SAVED_NOTE = "Saved with your leagues, so they follow your profile to other devices.";

  const state = {
    players: new Map(),
    byKey: new Map(),
    catalog: [],
    playerTags: {},
    rostered: new Map(), // player id -> names of the leagues they're on
    selected: [],
    pos: "",
    query: "",
    match: "all",
    sort: "tags",
    loaded: false,
    redraw: false, // a change arrived while a note form was open
  };

  // ---------- URL ----------

  function readUrl() {
    const params = new URLSearchParams(location.search);
    state.selected = [...new Set((params.get("tag") || "").split(",").filter(Boolean))];
    const pos = params.get("pos") || "";
    state.pos = ["QB", "RB", "WR", "TE", "K", "DST"].includes(pos) ? pos : "";
    state.match = params.get("match") === "any" ? "any" : "all";
    state.sort = SORTS.includes(params.get("sort")) ? params.get("sort") : "tags";
    state.query = (params.get("q") || "").slice(0, 100);
  }

  function writeUrl() {
    const params = new URLSearchParams();
    if (state.selected.length) params.set("tag", state.selected.join(","));
    if (state.pos) params.set("pos", state.pos);
    if (state.match === "any") params.set("match", "any");
    if (state.sort !== "tags") params.set("sort", state.sort);
    if (state.query.trim()) params.set("q", state.query.trim());
    const query = params.toString();
    history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
  }

  // ---------- Filtering and sorting ----------

  const tagKeys = (id) => new Set((state.playerTags[id] || []).map((t) => t.key));

  // Flagged players we have data for, once each, most recently flagged first.
  function flagged() {
    const out = [];
    for (const id of Flags.ids()) {
      const player = state.players.get(id);
      if (player) out.push(player);
    }
    return out;
  }

  function hits(player) {
    const keys = tagKeys(player.id);
    return state.selected.filter((k) => keys.has(k)).length;
  }

  // The text filter: every word must be in the player's name, team, or note. Accents and
  // punctuation are ignored, as in the finder's search ("nunez" finds Núñez).
  function matchesText(player) {
    const words = normalize(state.query).split(/\s+/).filter(Boolean);
    if (!words.length) return true;
    const text = normalize([player.name, player.team, Flags.note(player.id)].filter(Boolean).join(" "));
    return words.every((word) => text.includes(word));
  }

  function matches(player) {
    if (state.pos && player.position !== state.pos) return false;
    if (!matchesText(player)) return false;
    if (!state.selected.length) return true;
    const n = hits(player);
    return state.match === "all" ? n === state.selected.length : n > 0;
  }

  function sorted(players) {
    const order = new Map([...Flags.ids()].map((id, i) => [id, i]));
    const byProj = (a, b) => b.ros_projection - a.ros_projection;
    if (state.sort === "recent") return players.sort((a, b) => order.get(a.id) - order.get(b.id));
    if (state.sort === "proj" || !state.selected.length) return players.sort(byProj);
    return players.sort((a, b) => hits(b) - hits(a) || byProj(a, b));
  }

  // ---------- Rendering ----------

  const notInData = (n) => `${plural(n, "flagged player")} ${n === 1 ? "isn't" : "aren't"} in the current player data`;

  function render() {
    for (const button of els.pos.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.pos === state.pos));
    }
    for (const button of els.match.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.match === state.match));
    }
    for (const button of els.sort.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.sort === state.sort));
    }
    els.clear.disabled = state.selected.length === 0;
    if (!state.loaded) return;
    renderTags();
    renderList();
  }

  function renderTags() {
    const pool = flagged().filter((p) => !state.pos || p.position === state.pos);
    const counts = new Map();
    for (const player of pool) for (const key of tagKeys(player.id)) counts.set(key, (counts.get(key) || 0) + 1);
    const groups = CATEGORIES.map(([category, title]) => {
      // Only tags someone on the list has, plus any still chosen.
      const inGroup = state.catalog.filter((tag) => tag.category === category
        && (counts.has(tag.key) || state.selected.includes(tag.key)));
      if (!inGroup.length) return null;
      const group = el("div", "tag-group");
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", `${title} tags`);
      group.append(el("h3", "tag-group-head", title));
      const list = el("div", "tag-chips");
      for (const tag of inGroup) {
        const on = state.selected.includes(tag.key);
        const count = counts.get(tag.key) || 0;
        const chip = el("button", `tag-chip tag-${tag.category}`);
        chip.type = "button";
        chip.dataset.tag = tag.key;
        chip.setAttribute("aria-pressed", String(on));
        chip.title = tag.description;
        chip.append(el("span", "tag-chip-label", tag.label), el("span", "tag-chip-count", String(count)));
        chip.setAttribute("aria-label", `${tag.label}, ${plural(count, "flagged player")}. ${tag.description}`);
        list.append(chip);
      }
      group.append(list);
      return group;
    }).filter(Boolean);
    els.groups.replaceChildren(...(groups.length ? groups
      : [el("p", "section-note", "Tags show up here once you flag players who have them.")]));
  }

  function renderList() {
    const all = flagged();
    const missing = Flags.ids().size - all.length;
    if (!all.length) {
      const empty = el("li", "roster-empty flagged-empty");
      empty.append("No flagged players yet. Search above to flag one, or use the flag button in the ");
      const link = el("a", null, "player finder");
      link.href = "/finder/";
      empty.append(link, ".");
      els.list.replaceChildren(empty);
      els.note.textContent = missing ? `${notInData(missing)}.` : "";
      return;
    }
    const found = sorted(all.filter(matches));
    const chosen = state.selected.map((k) => state.byKey.get(k)).filter(Boolean);
    const what = chosen.length ? ` with ${chosen.map((t) => t.label).join(state.match === "all" ? " + " : " or ")}` : "";
    const how = { tags: chosen.length ? "most matching tags first" : "best projection first",
      proj: "best projection first", recent: "most recently flagged first" }[state.sort];
    const words = state.query.trim() ? ` matching “${state.query.trim()}”` : "";
    els.note.textContent = `${found.length} of ${plural(all.length, "flagged player")}${what}`
      + `${state.pos ? ` at ${state.pos}` : ""}${words}, ${how}.`
      + (missing ? ` ${notInData(missing)}.` : "");
    if (!found.length) {
      els.list.replaceChildren(el("li", "roster-empty", chosen.length > 1 && state.match === "all"
        ? "None of your flagged players has all of these tags. Try Any tag, or drop one."
        : `None of your flagged players match. Try another position${state.query.trim() ? ", filter," : ""} or tag.`));
      return;
    }
    els.list.replaceChildren(...found.map(row));
  }

  function row(player) {
    const item = el("li", `finder-item flagged-item pos-${player.position}`);
    item.dataset.player = player.id;
    const text = el("div", "finder-text");
    const name = el("a", "ss-chip-name", player.name);
    name.href = profileUrl(player.id);
    const meta = [player.position, player.team, player.injury_status].filter(Boolean).join(", ");
    text.append(name, el("span", "player-meta", meta));
    const leagues = state.rostered.get(player.id);
    if (leagues) text.append(el("span", "flagged-rostered", `On your roster in ${leagues.join(", ")}`));

    const side = el("div", "flagged-side");
    const proj = el("span", "finder-proj");
    proj.append(el("strong", null, player.ros_projection.toFixed(0)), el("span", null, " pts ROS"));
    side.append(proj, Flags.button(player, { compact: true }));

    const tags = el("ul", "finder-tags-list");
    tags.setAttribute("aria-label", `${player.name}'s tags`);
    for (const tag of state.playerTags[player.id] || []) {
      const def = state.byKey.get(tag.key);
      if (!def) continue;
      const on = state.selected.includes(tag.key);
      const pill = el("li", `tag-pill tag-${def.category}${on ? " is-on" : ""}`, def.label);
      if (tag.detail) {
        pill.title = tag.detail;
        pill.append(el("span", "visually-hidden", `: ${tag.detail}`));
      }
      tags.append(pill);
    }
    if (state.selected.length > 1) {
      tags.append(el("li", "flagged-hits", `${hits(player)} of ${state.selected.length} tags`));
    }
    item.append(avatar(player, "sm"), text, side, tags, Flags.noteEditor(player));
    return item;
  }

  // ---------- Events ----------

  function changed() {
    writeUrl();
    render();
  }

  function bind() {
    els.pos.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-pos]");
      if (!button) return;
      state.pos = button.dataset.pos;
      changed();
    });
    els.match.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-match]");
      if (!button) return;
      state.match = button.dataset.match;
      changed();
    });
    els.sort.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-sort]");
      if (!button) return;
      state.sort = button.dataset.sort;
      changed();
    });
    els.groups.addEventListener("click", (event) => {
      const chip = event.target.closest("button[data-tag]");
      if (!chip) return;
      const key = chip.dataset.tag;
      state.selected = state.selected.includes(key) ? state.selected.filter((k) => k !== key) : [...state.selected, key];
      changed();
      els.groups.querySelector(`button[data-tag="${CSS.escape(key)}"]`)?.focus();
    });
    els.filter.value = state.query;
    els.filter.addEventListener("input", () => {
      state.query = els.filter.value.slice(0, 100);
      writeUrl();
      if (state.loaded) renderList();
    });
    els.clear.addEventListener("click", () => {
      state.selected = [];
      changed();
    });
    $("flagged-setup").addEventListener("submit", (event) => event.preventDefault());
    // A flag changed here (a row's toggle, the search) or in another tab: redraw the list.
    // Focus on a row's toggle that just unflagged its player moves to the list's heading.
    // Another tab changed a roster: update the "On your roster" notes.
    Store.onChange(async () => {
      await rosters();
      if (state.loaded) redraw();
    });
    Flags.onChange(redraw);
    // A redraw held back by an open note form happens when it closes. Focus stays on the row's
    // note button, or goes to the list's heading if a filter on the note's old text took the
    // row away.
    els.list.addEventListener("flag-note-close", () => {
      if (!state.redraw) return;
      state.redraw = false;
      const focused = document.activeElement?.closest("[data-note]")?.dataset.note;
      render();
      if (!focused) return;
      const edit = els.list.querySelector(`[data-note="${CSS.escape(focused)}"] .flag-note-edit`);
      if (edit) edit.focus();
      else $("results-heading").focus({ preventScroll: true });
    });
  }

  // Redraws the list, unless a note form is open: redrawing would throw away what's being
  // typed, so the list catches up when the form closes (see "flag-note-close" above).
  function redraw() {
    if (els.list.querySelector(".flag-note:not([hidden]) > .flag-note-form:not([hidden])")) {
      state.redraw = true;
      return;
    }
    const hadFocus = els.list.contains(document.activeElement);
    render();
    if (hadFocus && !els.list.contains(document.activeElement)) $("results-heading").focus({ preventScroll: true });
  }

  async function rosters() {
    try {
      const { leagues } = await Store.list();
      state.rostered = new Map();
      for (const league of leagues) {
        for (const id of league.roster) {
          if (!state.rostered.has(id)) state.rostered.set(id, []);
          state.rostered.get(id).push(league.name);
        }
      }
    } catch {
      state.rostered = new Map(); // not essential: rows just don't say who's already yours
    }
  }

  async function loadData() {
    els.list.replaceChildren(el("li", "result-empty", "Loading your flagged players…"));
    let index;
    try {
      [state.players, index] = await Promise.all([
        loadPlayers(), getJson("/tags", "Couldn't load tags"), Flags.load(), rosters()]);
    } catch (error) {
      els.list.replaceChildren(errorBlock(error, loadData, { tag: "li" }));
      return;
    }
    state.catalog = index.tags;
    state.byKey = new Map(index.tags.map((t) => [t.key, t]));
    state.playerTags = index.players;
    state.selected = state.selected.filter((k) => state.byKey.has(k));
    state.loaded = true;
    // The profile's saved finder searches, to reopen from here (they're edited in the finder).
    Saved.panel({
      container: $("saved-searches"),
      players: () => state.players,
      playerTags: () => state.playerTags,
      tagLabels: () => new Map(state.catalog.map((t) => [t.key, t.label])),
    });
    els.search.disabled = false;
    els.search.placeholder = "Search name, team, position, or college";
    els.status.textContent = SAVED_NOTE;
    writeUrl();
    render();
  }

  function init() {
    readUrl();
    $("results-heading").tabIndex = -1;
    bind();
    createSearch({
      input: els.search,
      list: els.results,
      players: () => state.players,
      allowed: (p) => !Flags.has(p.id),
      onPick: async (player) => {
        const failure = await Flags.toggle(player);
        // Shown under the heading too: there's no button on the page to mark.
        els.status.textContent = failure ? `Couldn't flag ${player.name}. ${failure.message}` : SAVED_NOTE;
      },
    });
    render();
    loadData();
    noteDataStatus();
  }

  init();
})();
