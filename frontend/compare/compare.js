"use strict";

// Compare players: /compare/?p=ID&p=ID (2 to 4), from GET /players/compare. A table of the
// season-long rows (projection, points per game, red-zone touches, schedule, injury, tags),
// the best in each marked "Best" in text, not only color, then weekly charts side by side,
// one row per measure, each on a shared scale so the bars compare. The URL holds the players.

(() => {
  const {
    el, loadPlayers, avatar, profileUrl, getJson, errorBlock, noteDataStatus, createSearch, weeklyChart, percent, plural,
  } = window.PlayerUI;
  const $ = (id) => document.getElementById(id);
  const els = {
    search: $("compare-search"),
    results: $("compare-results"),
    chosen: $("compare-chosen"),
    error: $("compare-error"),
    status: $("compare-status"),
    result: $("compare-result"),
    table: $("compare-table"),
    charts: $("compare-charts"),
  };
  const MIN = 2;
  const MAX = 4; // as app/models/compare.py
  const ID_PATTERN = /^[A-Za-z0-9_-]{1,32}$/;

  const state = { players: new Map(), catalog: new Map(), chosen: [], loaded: false };
  let requestId = 0;

  // ---------- URL ----------

  function readUrl() {
    const ids = new URLSearchParams(location.search).getAll("p").filter((id) => ID_PATTERN.test(id));
    state.chosen = [...new Set(ids)];
    if (state.chosen.length > MAX) {
      els.error.textContent = `You can compare up to ${MAX} players, so only the first ${MAX} are shown.`;
      state.chosen = state.chosen.slice(0, MAX);
    }
  }

  function writeUrl() {
    const params = new URLSearchParams();
    for (const id of state.chosen) params.append("p", id);
    const query = params.toString();
    history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
  }

  // ---------- Choosing ----------

  function renderChosen() {
    if (!state.loaded) {
      els.chosen.replaceChildren(el("li", "result-empty", state.chosen.length ? "Loading players…" : ""));
      return;
    }
    const chosen = state.chosen.filter((id) => state.players.has(id));
    if (!chosen.length) {
      els.chosen.replaceChildren(el("li", "roster-empty", "No players yet. Search above to add the first one."));
      return;
    }
    els.chosen.replaceChildren(...chosen.map((id) => {
      const player = state.players.get(id);
      const item = el("li", `ss-chip pos-${player.position}`);
      const text = el("span", "ss-chip-text");
      const name = el("a", "ss-chip-name", player.name);
      name.href = profileUrl(id);
      text.append(name, el("span", "player-meta", `${player.position}, ${player.team}`));
      const remove = el("button", "btn-remove", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", `Remove ${player.name}`);
      remove.addEventListener("click", () => {
        state.chosen = state.chosen.filter((x) => x !== id);
        changed();
        els.search.focus();
      });
      item.append(avatar(player, "sm"), text, remove);
      return item;
    }));
  }

  function add(player) {
    if (state.chosen.includes(player.id)) return;
    if (state.chosen.length >= MAX) {
      els.error.textContent = `You can compare up to ${MAX} players. Remove one to add another.`;
      return;
    }
    state.chosen.push(player.id);
    changed();
  }

  function changed() {
    els.error.textContent = "";
    writeUrl();
    renderChosen();
    loadComparison();
  }

  // ---------- Comparing ----------

  async function loadComparison() {
    const id = ++requestId;
    const ids = state.chosen.filter((x) => state.players.has(x));
    if (ids.length < MIN) {
      els.result.hidden = true;
      els.status.textContent = ids.length ? "Add another player to compare." : "";
      return;
    }
    els.result.hidden = false;
    els.result.setAttribute("aria-busy", "true");
    const params = new URLSearchParams();
    for (const x of ids) params.append("ids", x);
    params.set("playoff_weeks", (await window.LeagueStore.activePlayoffWeeks()).join("-"));
    let comparison;
    try {
      comparison = await getJson(`/players/compare?${params}`, "Couldn't compare these players");
    } catch (error) {
      if (id !== requestId) return;
      els.result.setAttribute("aria-busy", "false");
      els.table.replaceChildren(errorBlock(error, loadComparison));
      els.charts.replaceChildren();
      return;
    }
    if (id !== requestId) return;
    els.result.setAttribute("aria-busy", "false");
    renderTable(comparison);
    renderCharts(comparison);
    // The result isn't a live region; one line says it changed.
    els.status.textContent = `Comparing ${comparison.players.map((p) => p.player.name).join(", ")}.`;
  }

  const fmt = (n) => (n == null ? "–" : Number(n).toFixed(1));

  // Rows of the table: label, what to show for a player, and the `leaders` key that marks the best.
  const ROWS = [
    ["Rest-of-season projection", (p) => `${fmt(p.ros_projection)} pts`, "ros_projection"],
    ["Points per game, season", (p) => (p.ppg_season == null ? "–" : `${fmt(p.ppg_season)} (${plural(p.games, "game")})`), "ppg_season"],
    ["Points per game, last 4", (p) => fmt(p.ppg_recent), "ppg_recent"],
    ["Red-zone touches", (p) => (p.red_zone_touches == null ? "–" : String(p.red_zone_touches)), "red_zone_touches"],
    ["Remaining schedule", (p) => (p.schedule_rank == null ? "–"
      : `${p.schedule_label ? `${p.schedule_label[0].toUpperCase()}${p.schedule_label.slice(1)}, ` : ""}`
        + `#${p.schedule_rank} of ${p.schedule_teams} at ${p.player.position}`),
    "schedule"],
    ["Injury status", (p) => p.player.injury_status || "Healthy", null],
  ];

  function renderTable(comparison) {
    const table = el("table", "compare-table");
    table.append(el("caption", "visually-hidden", "Players side by side"));
    const head = el("thead");
    const headRow = el("tr");
    headRow.append(el("td"));
    for (const p of comparison.players) {
      const th = el("th", `pos-${p.player.position}`);
      th.scope = "col";
      const name = el("a", "ss-chip-name", p.player.name);
      name.href = profileUrl(p.player.id);
      th.append(name, el("span", "player-meta", `${p.player.position}, ${p.player.team}`));
      headRow.append(th);
    }
    head.append(headRow);
    const body = el("tbody");
    for (const [label, show, key] of ROWS) {
      const row = el("tr");
      const th = el("th", null, label);
      th.scope = "row";
      row.append(th);
      const best = new Set(key ? comparison.leaders[key] || [] : []);
      for (const p of comparison.players) {
        const cell = el("td", best.has(p.player.id) ? "is-best" : null, show(p));
        if (best.has(p.player.id)) cell.append(" ", el("span", "compare-best", "Best"));
        row.append(cell);
      }
      body.append(row);
    }
    const tagRow = el("tr");
    const tagHead = el("th", null, "Tags");
    tagHead.scope = "row";
    tagRow.append(tagHead);
    for (const p of comparison.players) {
      const cell = el("td");
      if (!p.tags.length) cell.textContent = "–";
      else cell.append(tagList(p.tags));
      tagRow.append(cell);
    }
    body.append(tagRow);
    table.append(head, body);
    els.table.replaceChildren(table);
  }

  // Tag pills with the catalog's labels (the key, spaced out, if the catalog didn't load).
  function tagList(tags) {
    const list = el("ul", "finder-tags-list compare-tags");
    for (const tag of tags) {
      const def = state.catalog.get(tag.key);
      const pill = el("li", `tag-pill${def ? ` tag-${def.category}` : ""}`, def ? def.label : tag.key.replace(/_/g, " "));
      pill.title = tag.detail || def?.description || "";
      list.append(pill);
    }
    return list;
  }

  // One row per measure, a chart per player, all on the same scale for that measure (a fixed
  // top, or the highest value among them).
  const MEASURES = [
    ["Snap share", (w) => w.snap_pct, percent, 1],
    ["Target share", (w) => w.target_share, percent, null],
    ["Carry share", (w) => w.carry_share, percent, null],
    ["Fantasy points", (w) => w.points, (v) => v.toFixed(1), null],
  ];

  function renderCharts(comparison) {
    const withUsage = comparison.players.filter((p) => p.usage.available && p.usage.weeks.length);
    if (!withUsage.length) {
      els.charts.replaceChildren(el("p", "section-note", "Weekly usage appears once this season's stats are collected."));
      return;
    }
    const sections = [];
    for (const [title, value, format, fixedMax] of MEASURES) {
      const all = withUsage.flatMap((p) => p.usage.weeks.filter((w) => w.status === "played").map(value))
        .filter((v) => v != null);
      if (!all.some((v) => v > 0)) continue; // nobody has any (say, carry share for receivers)
      const max = fixedMax ?? Math.max(...all);
      const group = el("section", "compare-measure");
      group.setAttribute("aria-label", title);
      group.append(el("h3", null, title));
      const grid = el("div", "usage-charts compare-charts");
      for (const p of comparison.players) {
        if (!p.usage.available || !p.usage.weeks.length) {
          const empty = el("figure", "weekly-figure");
          empty.append(el("figcaption", null, p.player.name), el("p", "section-note", "No usage collected."));
          grid.append(empty);
          continue;
        }
        grid.append(weeklyChart({
          weeks: p.usage.weeks, title: p.player.name, label: `${p.player.name}, ${title.toLowerCase()}`, value, format, max,
        }));
      }
      group.append(grid);
      sections.push(group);
    }
    els.charts.replaceChildren(...sections);
  }

  // ---------- Start ----------

  async function init() {
    readUrl();
    renderChosen();
    noteDataStatus();
    createSearch({
      input: els.search,
      list: els.results,
      players: () => state.players,
      allowed: (p) => !state.chosen.includes(p.id),
      onPick: add,
      full: () => (state.chosen.length >= MAX ? `You can compare up to ${MAX} players. Remove one to add another.` : null),
    });
    // The tag catalog only labels the Tags row, so the page works without it.
    const catalog = getJson("/tags", "Couldn't load tags")
      .then((index) => new Map(index.tags.map((t) => [t.key, t])), () => new Map());
    try {
      [state.players, state.catalog] = await Promise.all([loadPlayers(), catalog]);
    } catch (error) {
      els.chosen.replaceChildren(errorBlock(error, init, { tag: "li" }));
      return;
    }
    state.loaded = true;
    els.search.disabled = false;
    els.search.placeholder = "Search name, team, position, or college";
    state.chosen = state.chosen.filter((id) => state.players.has(id));
    writeUrl();
    renderChosen();
    loadComparison();
  }

  init();
})();
