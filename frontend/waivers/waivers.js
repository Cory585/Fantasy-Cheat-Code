"use strict";

// Waiver wire: the best players on none of this profile's league rosters, from /waivers, each
// with its pickup score and reasons, and the bench player to drop from the chosen league.
// Filters live in the URL (/waivers/?h=week&pos=RB&teams=10). Names come from outside
// providers, so they're always inserted as text.

(() => {
  const { el, plural, profileUrl, errorBlock, noteDataStatus } = window.PlayerUI;
  const Store = window.LeagueStore;
  const Flags = window.Flags;
  const $ = (id) => document.getElementById(id);
  const els = {
    status: $("waiver-status"),
    horizon: $("waiver-horizon"),
    pos: $("waiver-pos"),
    show: $("waiver-show"),
    teams: $("waiver-teams"),
    league: $("waiver-league"),
    drop: $("waiver-drop"),
    dropBody: $("waiver-drop-body"),
    list: $("waiver-list"),
    note: $("pickups-note"),
  };
  const HORIZONS = ["ros", "week"];
  const POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"];
  const TEAM_OPTIONS = [8, 10, 12, 14, 16];
  const REASONS_SHOWN = 4;

  const state = {
    horizon: "ros", pos: "", show: "all", teams: 12,
    leagues: [], league: null, leaguesFailed: false, report: null, flagsFailed: false,
  };
  let requestId = 0;

  const fmt = (n) => (Math.round(n * 10) / 10).toLocaleString(undefined, { maximumFractionDigits: 1 });

  // ---------- URL ----------

  function readUrl() {
    const params = new URLSearchParams(location.search);
    state.horizon = HORIZONS.includes(params.get("h")) ? params.get("h") : "ros";
    const pos = (params.get("pos") || "").toUpperCase();
    state.pos = POSITIONS.includes(pos) ? pos : "";
    const teams = Number(params.get("teams"));
    state.teams = TEAM_OPTIONS.includes(teams) ? teams : 12;
    state.show = params.get("show") === "flagged" ? "flagged" : "all";
  }

  function writeUrl() {
    const params = new URLSearchParams();
    if (state.horizon !== "ros") params.set("h", state.horizon);
    if (state.pos) params.set("pos", state.pos);
    if (state.teams !== 12) params.set("teams", state.teams);
    if (state.show !== "all") params.set("show", state.show);
    const query = params.toString();
    history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
  }

  // ---------- Controls ----------

  function press(group, attribute, value) {
    for (const button of group.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset[attribute] === value));
    }
  }

  function renderControls() {
    press(els.horizon, "horizon", state.horizon);
    press(els.pos, "pos", state.pos);
    press(els.show, "show", state.show);
    els.teams.value = String(state.teams);
  }

  // Built once per set of leagues, so choosing from the <select> doesn't lose focus.
  let pickerFor = null;
  function renderLeaguePicker() {
    if (!state.leagues.length) {
      els.league.replaceChildren();
      pickerFor = null;
      return;
    }
    const key = state.leagues.map((l) => `${l.id}:${l.name}`).join("|");
    const select = els.league.querySelector("select");
    if (select && pickerFor === key) {
      if (state.league) select.value = state.league.id;
      return;
    }
    pickerFor = key;
    els.league.replaceChildren(Store.picker({
      id: "waiver-league-select",
      leagues: state.leagues,
      active: state.league,
      onSelect: (id) => {
        state.league = state.leagues.find((l) => l.id === id) || state.league;
        load();
      },
    }));
  }

  // ---------- Results ----------

  function reasonList(reasons) {
    const list = el("ul", "waiver-reasons");
    for (const r of reasons.slice(0, REASONS_SHOWN)) {
      list.append(el("li", r.effect === "plus" ? "is-plus" : r.effect === "minus" ? "is-minus" : "", r.text));
    }
    return list;
  }

  function row(candidate) {
    const p = candidate.player;
    const item = el("li", `finder-item waiver-item pos-${p.position}`);
    item.dataset.player = p.id;
    item.append(el("span", "waiver-rank", String(candidate.rank)));
    const text = el("div", "finder-text");
    const name = el("a", "ss-chip-name", p.name);
    name.href = profileUrl(p.id);
    text.append(name, el("span", "player-meta", [p.position, p.team, p.injury_status].filter(Boolean).join(", ")));
    if (candidate.opening) text.append(el("span", "chip chip-easy waiver-opening", `Opening: ${candidate.opening} out`));
    text.append(reasonList(candidate.reasons), Flags.noteLine(p));

    const side = el("div", "flagged-side waiver-side");
    const score = el("span", "waiver-score", fmt(candidate.projection));
    const unit = state.report.horizon === "week" ? "pts this week" : "pts rest of season";
    score.append(el("span", "waiver-unit", ` ${unit}`));
    side.append(score);
    if (candidate.bonus > 0) side.append(el("span", "waiver-bonus", `+${fmt(candidate.bonus)} for role`));
    side.append(Flags.button(p, { compact: true }));
    item.append(text, side);
    return item;
  }

  function renderDrop() {
    const drop = state.report?.drop;
    els.drop.hidden = !drop;
    if (!drop) {
      els.dropBody.replaceChildren();
      return;
    }
    const line = el("p", "waiver-drop-line");
    const name = el("a", "ss-chip-name", drop.player.name);
    name.href = profileUrl(drop.player.id);
    line.append(name, el("span", "player-meta", ` ${drop.player.position}, ${drop.player.team}`));
    $("drop-heading").textContent = state.league ? `Drop to make room in ${state.league.name}` : "Drop to make room";
    els.dropBody.replaceChildren(line, el("p", "section-note", drop.reason));
  }

  function shown() {
    const all = state.report?.candidates || [];
    return state.show === "flagged" ? all.filter((c) => Flags.has(c.player.id)) : all;
  }

  function render() {
    renderControls();
    if (!state.report) return;
    renderDrop();
    const rows = shown();
    if (rows.length) {
      els.list.replaceChildren(...rows.map(row));
    } else {
      let text = "No players to pick up for these filters.";
      if (state.show === "flagged") {
        text = state.flagsFailed
          ? "Your flagged players couldn't be loaded. Reload to try again."
          : "None of your flagged players are among the best pickups. Flag waiver targets from the list or the player finder.";
      }
      els.list.replaceChildren(el("li", "roster-empty", text));
    }
    const report = state.report;
    const excluded = report.excluded
      ? `${plural(report.excluded, "rostered player")} from your leagues left out.`
      : "None of your leagues has a roster yet, so nobody is left out. Add your team on My team.";
    els.note.textContent = [excluded, ...report.warnings].join(" ");
    const when = report.horizon === "week" ? `week ${report.week}` : `the rest of the season from week ${report.week}`;
    els.status.textContent = `${plural(rows.length, "pickup")} for ${when}, ${report.teams}-team league.`;
  }

  async function load() {
    const id = ++requestId;
    renderControls();
    writeUrl();
    els.list.setAttribute("aria-busy", "true");
    const params = new URLSearchParams({ horizon: state.horizon, teams: state.teams });
    if (state.pos) params.set("position", state.pos);
    if (state.league) params.set("league", state.league.id);
    let report;
    try {
      report = await Store.waivers(params);
    } catch (error) {
      if (id !== requestId) return;
      els.list.removeAttribute("aria-busy");
      els.list.replaceChildren(errorBlock(error, load, { tag: "li" }));
      els.status.textContent = "";
      return;
    }
    if (id !== requestId) return;
    els.list.removeAttribute("aria-busy");
    state.report = report;
    render();
  }

  async function loadLeagues() {
    try {
      const { leagues } = await Store.list();
      state.leagues = leagues;
      state.league = leagues.length ? Store.activeLeague(leagues) : null;
      state.leaguesFailed = false;
    } catch {
      state.leaguesFailed = true;
    }
    renderLeaguePicker();
  }

  async function loadFlags() {
    try {
      await Flags.load();
      state.flagsFailed = false;
    } catch {
      state.flagsFailed = true;
    }
  }

  function bind() {
    const pick = (group, attribute, apply) => group.addEventListener("click", (event) => {
      const button = event.target.closest(`button[data-${attribute}]`);
      if (!button) return;
      apply(button.dataset[attribute]);
    });
    pick(els.horizon, "horizon", (value) => {
      if (value === state.horizon) return;
      state.horizon = value;
      load();
    });
    pick(els.pos, "pos", (value) => {
      if (value === state.pos) return;
      state.pos = value;
      load();
    });
    // Flagged is a view of the same list: no new request.
    pick(els.show, "show", (value) => {
      state.show = value;
      writeUrl();
      render();
    });
    els.teams.addEventListener("change", () => {
      state.teams = Number(els.teams.value);
      load();
    });
    $("waiver-setup").addEventListener("submit", (event) => event.preventDefault());
    Flags.onChange(() => {
      state.flagsFailed = false;
      if (state.show === "flagged") render();
    });
    // Another tab changed the leagues: rosters (who's available) and the drop may have changed.
    Store.onChange(async () => {
      await loadLeagues();
      load();
    });
  }

  async function init() {
    readUrl();
    bind();
    renderControls();
    noteDataStatus();
    await Promise.all([loadLeagues(), loadFlags()]);
    load();
  }

  init();
})();
