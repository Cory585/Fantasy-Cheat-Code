"use strict";

// Injury report: fantasy players on a week's injury report (/injuries), split into those new
// to it and those still on it, narrowed by team, position, your lineup (a league's roster),
// or your flagged players. Filters live in the URL
// (?show=lineup&league=<id>&pos=WR&team=KC&week=10), so a view can be shared.

(() => {
  const {
    el, loadPlayers, loadMeta, avatar, profileUrl, getJson, errorBlock, noteDataStatus, plural, formatWhen, TEAM_NAMES,
  } = window.PlayerUI;
  const Store = window.LeagueStore;
  const Flags = window.Flags;
  const $ = (id) => document.getElementById(id);
  const els = {
    status: $("injury-status"),
    freshness: $("injury-freshness"),
    show: $("injury-show"),
    pos: $("injury-pos"),
    team: $("injury-team"),
    week: $("injury-week"),
    league: $("injury-league"),
    newList: $("new-list"),
    newNote: $("new-note"),
    stillList: $("still-list"),
    stillNote: $("still-note"),
  };
  const SHOWS = ["all", "lineup", "flagged"];
  const POSITIONS = ["QB", "RB", "WR", "TE", "K"];
  // Text first, color second: each status also has its own word on the badge.
  const STATUS_CLASS = { "Injured reserve": "is-ir", Out: "is-out", Doubtful: "is-doubtful", Questionable: "is-questionable" };

  const state = {
    players: new Map(),
    report: null,
    meta: null, // /meta, for when the reports were collected
    leagues: [],
    league: null,
    show: "all",
    pos: "",
    team: "",
    week: null, // null: the latest report
    leaguesFailed: false,
    flagsFailed: false,
  };
  let requestId = 0;

  // ---------- URL ----------

  function readUrl() {
    const params = new URLSearchParams(location.search);
    state.show = SHOWS.includes(params.get("show")) ? params.get("show") : "all";
    state.pos = POSITIONS.includes(params.get("pos")) ? params.get("pos") : "";
    const team = (params.get("team") || "").toUpperCase();
    state.team = Object.hasOwn(TEAM_NAMES, team) ? team : "";
    const week = Number(params.get("week"));
    state.week = Number.isInteger(week) && week >= 1 && week <= 22 ? week : null;
  }

  function writeUrl() {
    const params = new URLSearchParams();
    if (state.show !== "all") params.set("show", state.show);
    if (state.show === "lineup" && state.league) params.set("league", state.league.id);
    if (state.pos) params.set("pos", state.pos);
    if (state.team) params.set("team", state.team);
    if (state.week != null) params.set("week", state.week);
    const query = params.toString();
    history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
  }

  // ---------- Filtering ----------

  function inView(entry) {
    const player = state.players.get(entry.player_id);
    if (!player) return false;
    if (state.pos && player.position !== state.pos) return false;
    if (state.team && player.team !== state.team) return false;
    if (state.show === "lineup") return Boolean(state.league && state.league.roster.includes(player.id));
    if (state.show === "flagged") return Flags.has(player.id);
    return true;
  }

  // ---------- Rendering ----------

  function renderControls() {
    for (const button of els.show.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.show === state.show));
    }
    for (const button of els.pos.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.pos === state.pos));
    }
    els.team.value = state.team;
    renderLeaguePicker();
  }

  // Built once per set of leagues, not on every render: replacing the <select> while someone
  // is choosing from it would throw their keyboard focus back to the page.
  let pickerFor = null;
  function renderLeaguePicker() {
    const show = state.show === "lineup" && state.leagues.length > 1;
    els.league.hidden = !show;
    if (!show) {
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
      id: "injury-league-select",
      leagues: state.leagues,
      active: state.league,
      onSelect: (id) => {
        state.league = state.leagues.find((l) => l.id === id) || state.league;
        changed();
      },
    }));
  }

  function renderWeeks() {
    const weeks = state.report?.weeks || [];
    els.week.disabled = weeks.length < 2;
    if (!weeks.length) {
      els.week.replaceChildren(el("option", null, "Latest status"));
      return;
    }
    els.week.replaceChildren(...[...weeks].reverse().map((week) => {
      const option = el("option", null, `Week ${week}`);
      option.value = String(week);
      return option;
    }));
    els.week.value = String(state.report.week);
  }

  function emptyText(section) {
    if (state.show === "lineup") {
      if (state.leaguesFailed) return "Your leagues couldn't be loaded, so your lineup can't be shown. Reload to try again.";
      if (!state.league || !state.league.roster.length) return null; // explained once, in the first list
    }
    if (state.show === "flagged") {
      if (state.flagsFailed) return "Your flagged players couldn't be loaded. Reload to try again.";
      if (!Flags.ids().size) return null;
    }
    const who = { all: "players", lineup: "players on your roster", flagged: "flagged players" }[state.show];
    const where = [state.pos ? state.pos : null, state.team ? TEAM_NAMES[state.team] : null].filter(Boolean).join(", ");
    return section === "new"
      ? `No ${who}${where ? ` (${where})` : ""} are new to the report this week.`
      : `No ${who}${where ? ` (${where})` : ""} are still on the report.`;
  }

  // A one-time explanation when the chosen group has nobody in it at all.
  function setupMessage() {
    if (state.show === "lineup" && !state.leaguesFailed && (!state.league || !state.league.roster.length)) {
      const item = el("li", "roster-empty");
      item.append("Add your roster on ");
      const link = el("a", null, "My team");
      link.href = "/team/";
      item.append(link, " to see your lineup's injuries here.");
      return item;
    }
    if (state.show === "flagged" && !state.flagsFailed && !Flags.ids().size) {
      const item = el("li", "roster-empty");
      item.append("You haven't flagged anyone yet. Flag waiver targets on ");
      const link = el("a", null, "Flagged players");
      link.href = "/flagged/";
      item.append(link, " or in the player finder.");
      return item;
    }
    return null;
  }

  function render() {
    renderControls();
    if (!state.report) return;
    const entries = state.report.players.filter(inView);
    const fresh = entries.filter((e) => e.new);
    const still = entries.filter((e) => !e.new);
    const setup = setupMessage();
    fill(els.newList, fresh, setup || el("li", "roster-empty", emptyText("new")));
    fill(els.stillList, still, setup ? null : el("li", "roster-empty", emptyText("still")));
    const week = state.report.week;
    if (setup) {
      els.newNote.textContent = "";
      els.stillNote.textContent = "";
    } else {
      els.newNote.textContent = week == null
      ? "There's no weekly injury report yet, so nobody can be marked new."
        : `${plural(fresh.length, "player")} who weren't on their team's previous report.`;
      els.stillNote.textContent = `${plural(still.length, "player")} listed last time too, or out long term.`;
    }
    els.status.textContent = week == null
      ? "Showing the latest synced injury statuses. A weekly report appears once injuries are collected."
      : `Week ${week} injury report, ${state.report.season} season.`;
    renderFreshness();
  }

  // When the reports were collected, which teams' latest report is from an earlier week (they
  // file Wednesday to Friday, so early in the week many still show last week's), and a warning
  // when the collection is more than 2 days old during the season (from /meta).
  function renderFreshness() {
    const report = state.meta?.data?.injury_report;
    const when = report ? formatWhen(report.collected_at) : "";
    if (!when) {
      els.freshness.replaceChildren();
      els.freshness.classList.remove("is-error");
      return;
    }
    const parts = [`Reports collected ${when}.`];
    // From the server, which leaves out teams on bye that week (they don't file).
    const behind = report.behind || [];
    if (report.latest_week != null && behind.length) {
      parts.push(`${behind.join(", ")} ${behind.length === 1 ? "hasn't" : "haven't"} filed a week ${report.latest_week} report yet.`);
    }
    if (report.stale) {
      parts.unshift("The injury report hasn't been collected in more than 2 days, so newer reports may be missing.");
    }
    els.freshness.textContent = parts.join(" ");
    els.freshness.classList.toggle("is-error", !!report.stale);
  }

  function fill(list, entries, empty) {
    if (!entries.length) {
      list.replaceChildren(...(empty ? [empty] : []));
      return;
    }
    list.replaceChildren(...entries.map(row));
  }

  function row(entry) {
    const player = state.players.get(entry.player_id);
    const item = el("li", `finder-item injury-item pos-${player.position}`);
    item.dataset.player = player.id;
    const text = el("div", "finder-text");
    const name = el("a", "ss-chip-name", player.name);
    name.href = profileUrl(player.id);
    text.append(name, el("span", "player-meta", [player.position, player.team].filter(Boolean).join(", ")));
    const onRoster = state.leagues.filter((l) => l.roster.includes(player.id)).map((l) => l.name);
    if (onRoster.length) text.append(el("span", "flagged-rostered", `On your roster in ${onRoster.join(", ")}`));
    text.append(Flags.noteLine(player));

    const side = el("div", "flagged-side");
    const label = entry.status || entry.practice || "Listed";
    const badge = el("span", `injury-badge ${STATUS_CLASS[entry.status] || "is-practice"}`);
    // "IR" keeps the badge short beside long names on a phone; the full words are read out.
    if (entry.status === "Injured reserve") {
      badge.title = label;
      badge.append(el("span", null, "IR"), el("span", "visually-hidden", ` (${label})`));
    } else {
      badge.textContent = label;
    }
    side.append(badge, Flags.button(player, { compact: true }));

    const details = el("p", "injury-details");
    const parts = [
      entry.injury && !/^not injury related/i.test(entry.injury) ? entry.injury : null,
      entry.status && entry.practice ? entry.practice : null,
      entry.source === "status" ? "From the latest injury status" : null,
      // A team that hasn't filed this week's report yet (or is on bye) shows its last one.
      entry.week != null && entry.week !== state.report.week ? `From the week ${entry.week} report` : null,
      entry.last_week ? `Last report: ${entry.last_week}` : null,
    ].filter(Boolean);
    details.textContent = parts.join(" · ");
    item.append(avatar(player, "sm"), text, side);
    if (parts.length) item.append(details);
    return item;
  }

  // ---------- Loading ----------

  function changed() {
    writeUrl();
    render();
  }

  async function loadReport() {
    const id = ++requestId;
    const busy = [els.newList, els.stillList];
    if (state.report) busy.forEach((list) => list.setAttribute("aria-busy", "true"));
    else els.newList.replaceChildren(el("li", "result-empty", "Loading the injury report…"));
    let report;
    try {
      report = await getJson(state.week != null ? `/injuries?week=${state.week}` : "/injuries", "Couldn't load the injury report");
    } catch (error) {
      if (id !== requestId) return;
      busy.forEach((list) => list.removeAttribute("aria-busy"));
      if (error.status === 404 && state.week != null) {
        state.week = null; // a week from an old link: show the latest instead
        writeUrl();
        loadReport();
        return;
      }
      if (state.report) {
        // Keep showing the last report that loaded, and put the week control and URL back
        // to it, so a filter click afterwards doesn't draw one week under another's label.
        const shown = state.report.week;
        state.week = shown === state.report.weeks.at(-1) ? null : shown;
        renderWeeks();
        writeUrl();
      }
      els.newList.replaceChildren(errorBlock(error, loadReport, { tag: "li" }));
      els.stillList.replaceChildren();
      return;
    }
    if (id !== requestId) return;
    busy.forEach((list) => list.removeAttribute("aria-busy"));
    state.report = report;
    renderWeeks();
    render();
  }

  async function loadLeagues() {
    try {
      const { leagues } = await Store.list();
      state.leagues = leagues;
      state.league = Store.activeLeague(leagues);
      state.leaguesFailed = false;
    } catch {
      state.leaguesFailed = true;
    }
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
    els.show.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-show]");
      if (!button) return;
      state.show = button.dataset.show;
      changed();
    });
    els.pos.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-pos]");
      if (!button) return;
      state.pos = button.dataset.pos;
      changed();
    });
    els.team.addEventListener("change", () => {
      state.team = els.team.value;
      changed();
    });
    els.week.addEventListener("change", () => {
      const week = Number(els.week.value);
      state.week = week === state.report?.weeks.at(-1) ? null : week;
      writeUrl();
      loadReport();
    });
    $("injury-setup").addEventListener("submit", (event) => event.preventDefault());
    // Flagging from a row, or another tab changing leagues or flags, can change what's shown.
    Flags.onChange(() => {
      state.flagsFailed = false; // the flags just loaded (here or after another tab's change)
      render();
    });
    Store.onChange(async () => {
      await loadLeagues();
      render();
    });
  }

  async function init() {
    readUrl();
    for (const [code, name] of Object.entries(TEAM_NAMES).sort((a, b) => a[1].localeCompare(b[1]))) {
      const option = el("option", null, name);
      option.value = code;
      els.team.append(option);
    }
    bind();
    renderControls();
    noteDataStatus();
    loadMeta().then((meta) => {
      state.meta = meta;
      renderFreshness();
    });
    loadAll();
  }

  async function loadAll() {
    els.newList.replaceChildren(el("li", "result-empty", "Loading the injury report…"));
    try {
      [state.players] = await Promise.all([loadPlayers(), loadLeagues(), loadFlags()]);
    } catch (error) {
      els.newList.replaceChildren(errorBlock(error, loadAll, { tag: "li" }));
      return;
    }
    renderControls();
    writeUrl();
    loadReport();
  }

  init();
})();
