"use strict";

// Defense breakdown: the best defenses to start this week, one team's position groups, unit
// results, fantasy points allowed, and next DST projections, plus a sortable league table. Data
// comes from /defenses/week, /defenses, and /defenses/{team}. Names come from outside providers,
// so they're always inserted as text.

(() => {
  const { el, ordinal, getJson, errorBlock, avatar, loadMeta } = window.PlayerUI;
  const Store = window.LeagueStore;
  const Flags = window.Flags;
  const $ = (id) => document.getElementById(id);
  const els = {
    status: $("data-status"),
    select: $("team-select"),
    error: $("df-error"),
    team: $("df-team"),
    logo: $("df-logo"),
    name: $("df-team-name"),
    games: $("df-games"),
    tiles: $("df-tiles"),
    groups: $("df-groups"),
    units: $("df-units"),
    allowed: $("df-allowed"),
    upcoming: $("df-upcoming"),
    upcomingNote: $("df-upcoming-note"),
    playoffs: $("df-playoffs"),
    playoffsHeading: $("playoffs-heading"),
    playoffsNote: $("df-playoffs-note"),
    league: $("df-league"),
    head: $("df-table-head"),
    body: $("df-table-body"),
    week: $("df-week"),
    weekSelect: $("df-week-select"),
    weekHeading: $("df-week-heading"),
    weekStatus: $("df-week-status"),
    weekError: $("df-week-error"),
    weekList: $("df-week-list"),
    weekMore: $("df-week-more"),
    weekExtra: $("df-week-extra"),
  };
  const WEEK_SHOWN = 8; // defenses listed before "Show all"
  const LEAGUE_WAIT_MS = 1500;
  const WEEK_REASONS = 3;
  const STORAGE_KEY = "fcc.defense.team";
  const GROUPS = [["DL", "Line"], ["LB", "Linebackers"], ["CB", "Corners"], ["S", "Safeties"]];
  const PERCENT_STATS = new Set(["sack_rate", "int_rate"]);
  const ABBREVIATIONS = { tfl: "TFL", qb_hits: "QB hits", pass_defended: "PD", ints: "INT",
                          forced_fumbles: "FF", sacks: "Sacks", tackles: "Tackles" };

  let league = null;
  let sort = { key: "overall_rank", ascending: true };
  let loading = 0; // id of the latest team request, so a slow older one can't overwrite it
  let shown = null; // the team whose breakdown is on screen
  const best = { data: null, all: false, loading: 0, rostered: new Set() };
  // The active league's fantasy playoff weeks (from My team), or the usual 15-17.
  let playoffWeeks = Store.DEFAULT_PLAYOFF_WEEKS;
  const leaguesLoaded = loadRostered();

  // ---------- helpers ----------

  // Top quarter of the league reads as a strength, bottom quarter as a weakness.
  function tone(rank, teams) {
    if (!teams) return "";
    if (rank <= Math.ceil(teams / 4)) return "is-good";
    if (rank > teams - Math.ceil(teams / 4)) return "is-bad";
    return "";
  }

  function rankPill(rank, teams, label) {
    const pill = el("span", `df-rank ${tone(rank, teams)}`, ordinal(rank));
    pill.title = `${ordinal(rank)} of ${teams}${label ? ` in ${label.toLowerCase()}` : ""}`;
    return pill;
  }

  function formatValue(key, value) {
    if (PERCENT_STATS.has(key)) return `${(value * 100).toFixed(1)}%`;
    if (key === "epa_per_dropback") return `${value > 0 ? "+" : ""}${value.toFixed(3)}`;
    if (Math.abs(value) >= 100) return value.toFixed(0);
    return value.toFixed(value >= 10 ? 1 : 2);
  }

  // A bar that fills further the better the rank (1st = full), shaded from green at the top
  // of the league through amber to red at the bottom. The color tokens are per theme in
  // styles.css; mixing in OKLCH keeps the in-between shades bright instead of muddy.
  function rankMeter(rank, teams) {
    const track = el("span", "df-meter");
    track.setAttribute("aria-hidden", "true");
    const fill = el("span", "df-meter-fill");
    const pct = teams > 1 ? Math.round(((teams - rank) / (teams - 1)) * 100) : 100;
    fill.style.width = `${pct}%`;
    fill.style.background = pct >= 50
      // oklab, not oklch: oklch takes the short way round the hue wheel from blue to yellow,
      // through green, which a red-green color-blind reader can't tell from the vermillion end.
      ? `color-mix(in oklab, var(--meter-top) ${(pct - 50) * 2}%, var(--meter-mid))`
      : `color-mix(in oklab, var(--meter-mid) ${pct * 2}%, var(--meter-bottom))`;
    track.append(fill);
    return track;
  }

  function teamName(summary) {
    return summary.name || summary.team;
  }

  // A failed request, with a button to try it again; showError(null) clears it.
  function showError(error, retry) {
    // Unhide first: an alert added inside a hidden element may never be announced.
    els.error.hidden = !error;
    els.error.replaceChildren(...(error ? [errorBlock(error, retry)] : []));
  }

  function remember(team) {
    try { localStorage.setItem(STORAGE_KEY, team); } catch { /* storage blocked: fine */ }
  }

  function recalled() {
    try { return localStorage.getItem(STORAGE_KEY); } catch { return null; }
  }

  // ---------- team breakdown ----------

  function renderHero(data) {
    const s = data.summary;
    els.logo.replaceChildren(avatar({ name: teamName(s), team: s.team, position: "DST" }, "md"));
    els.name.textContent = teamName(s);
    els.games.textContent = `${data.season} season, ${s.games} game${s.games === 1 ? "" : "s"} through week ${data.through_week}`;
    const tiles = [
      ["Position groups", `${ordinal(s.overall_rank)}`, s.overall_rank, "average of the four group ranks"],
      ["Points allowed", `${s.points_allowed_pg.toFixed(1)}`, s.points_allowed_rank, "per game"],
      ["DST points", `${s.dst_ppg.toFixed(1)}`, s.dst_rank, "per game, standard scoring"],
    ];
    els.tiles.replaceChildren(...tiles.map(([label, value, rank, note]) => {
      const tile = el("div", `df-tile ${tone(rank, league.teams.length)}`);
      const dd = el("dd", "df-tile-value", value);
      if (label !== "Position groups") dd.append(el("span", "df-tile-rank", ` · ${ordinal(rank)}`));
      tile.append(el("dt", "df-tile-label", label), dd, el("span", "df-tile-note", note));
      return tile;
    }));
  }

  function statRows(stats, groupLabel) {
    const list = el("ul", "df-stats");
    for (const stat of stats) {
      const row = el("li", "df-stat");
      const label = el("span", "df-stat-label", stat.label);
      if (stat.lower_is_better) label.title = "Lower is better";
      row.append(label, el("span", "df-stat-value", formatValue(stat.key, stat.value)),
                 rankPill(stat.rank, stat.teams, stat.label), rankMeter(stat.rank, stat.teams));
      list.append(row);
    }
    list.setAttribute("aria-label", `${groupLabel} stats with league ranks`);
    return list;
  }

  function renderGroups(groups) {
    els.groups.replaceChildren(...groups.map((group) => {
      const card = el("article", `df-card ${tone(group.rank, group.teams)}`);
      const head = el("div", "df-card-head");
      const title = el("div", "df-card-title");
      title.append(el("h3", "df-card-heading", group.label), el("span", "df-card-sub", `${group.key} · per game`));
      const big = el("div", "df-card-rank");
      big.append(el("span", "df-card-rank-num", ordinal(group.rank)), el("span", "df-card-rank-of", `of ${group.teams}`));
      head.append(title, big);
      card.append(head, statRows(group.stats, group.label));

      if (group.players.length) {
        const shown = group.stats.slice(0, 3).map((s) => s.key);
        const players = el("ol", "df-players");
        players.setAttribute("aria-label", `${group.label}: top players`);
        for (const p of group.players) {
          const item = el("li", "df-player");
          const who = el("span", "df-player-name", p.name);
          who.append(el("span", "df-player-pos", ` ${p.position}`));
          const total = (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1));
          const line = shown.map((k) => `${total(p.stats[k] ?? 0)} ${ABBREVIATIONS[k] || k}`).join(" · ");
          item.append(who, el("span", "df-player-line", `${line} · ${p.games} G`));
          players.append(item);
        }
        card.append(el("h4", "df-players-heading", "Top players"), players);
      }
      return card;
    }));
  }

  function renderUnits(units) {
    els.units.replaceChildren(...units.map((unit) => {
      const card = el("article", "df-card df-unit");
      card.append(el("h3", "df-card-heading", unit.label), statRows(unit.stats, unit.label));
      return card;
    }));
  }

  function renderAllowed(rows) {
    els.allowed.replaceChildren(...rows.map((row) => {
      const tile = el("div", `df-allowed-tile ${tone(row.rank, row.teams)}`);
      tile.append(el("span", "df-allowed-pos", row.position), el("span", "df-allowed-value", row.points_per_game.toFixed(1)),
                  el("span", "df-allowed-rank", `${ordinal(row.rank)} toughest`));
      return tile;
    }));
  }

  function renderUpcoming(games) {
    const withModel = games.filter((g) => g.projection != null);
    els.upcomingNote.textContent = games.length && !withModel.length
      ? "Defense projections aren't available yet."
      : "Projected fantasy points from the DST matchup model, ranked against every defense playing that week.";
    if (!games.length) {
      els.upcoming.replaceChildren(el("li", "df-empty", "No upcoming games in this season's schedule."));
      return;
    }
    els.upcoming.replaceChildren(...games.map(gameItem));
  }

  function gameItem(g) {
    const item = el("li", `df-game ${g.rank ? tone(g.rank, g.teams) : ""}`);
    const when = el("div", "df-game-when");
    when.append(el("span", "df-game-week", `Week ${g.week}`), el("span", "df-game-opp", `${g.home ? "vs" : "at"} ${g.opponent}`));
    const proj = el("div", "df-game-proj");
    if (g.projection != null) {
      proj.append(el("span", "df-game-points", g.projection.toFixed(1)), el("span", "df-game-rank", `${ordinal(g.rank)} of ${g.teams}`));
    } else {
      proj.append(el("span", "df-game-rank", "No projection"));
    }
    item.append(when, proj);
    if (g.factors.length) {
      const reasons = el("ul", "df-game-factors");
      for (const [text, points] of g.factors) {
        reasons.append(el("li", points >= 0 ? "is-plus" : "is-minus", `${points >= 0 ? "+" : "−"}${Math.abs(points).toFixed(1)} ${text}`));
      }
      item.append(reasons);
    }
    return item;
  }

  function renderPlayoffs(data) {
    const [first, last] = data.playoff_weeks || playoffWeeks;
    els.playoffsHeading.textContent = `Fantasy playoffs, ${first === last ? `week ${first}` : `weeks ${first}–${last}`}`;
    const games = data.playoffs || [];
    if (!games.length) {
      els.playoffsNote.textContent = "Playoff games show once this season's schedule is loaded.";
      els.playoffs.replaceChildren();
      return;
    }
    const byes = games.filter((g) => !g.opponent).map((g) => g.week);
    els.playoffsNote.textContent = byes.length
      ? `On bye in week ${byes.join(" and ")}: you'll need another defense then.`
      : "Each playoff week's DST projection. Set your league's playoff weeks on My team.";
    els.playoffs.replaceChildren(...games.map((g) => {
      if (!g.opponent) {
        const item = el("li", "df-game is-bad");
        const when = el("div", "df-game-when");
        when.append(el("span", "df-game-week", `Week ${g.week}`), el("span", "df-game-opp", "Bye"));
        item.append(when, el("div", "df-game-proj"));
        return item;
      }
      if (g.played) {
        const item = el("li", "df-game");
        const when = el("div", "df-game-when");
        when.append(el("span", "df-game-week", `Week ${g.week}`), el("span", "df-game-opp", `${g.home ? "vs" : "at"} ${g.opponent}`));
        const proj = el("div", "df-game-proj");
        proj.append(el("span", "df-game-rank", "Final"));
        item.append(when, proj);
        return item;
      }
      return gameItem(g);
    }));
  }

  // While another team loads, dim the one on screen and mark it busy for screen readers.
  function setBusy(busy) {
    els.team.setAttribute("aria-busy", String(busy));
    els.team.classList.toggle("is-stale", busy);
  }

  async function showTeam(team, { push = true } = {}) {
    const id = ++loading;
    els.select.value = team;
    showError(null);
    setBusy(true);
    let data;
    try {
      // The playoff weeks come from the active league; a slow league lookup doesn't hold up the
      // breakdown for long (the usual 15-17 are shown instead).
      await Promise.race([leaguesLoaded, new Promise((resolve) => { setTimeout(resolve, LEAGUE_WAIT_MS); })]);
      // A lookup slower than that still sets the league's weeks: show them once it lands.
      const requested = playoffWeeks.join("-");
      leaguesLoaded.then(() => {
        if (id === loading && playoffWeeks.join("-") !== requested) showTeam(team, { push: false });
      });
      const path = `/defenses/${encodeURIComponent(team)}`;
      try {
        data = await getJson(`${path}?playoff_weeks=${playoffWeeks.join("-")}`, "Couldn't load that defense");
      } catch (error) {
        if (error.status !== 422) throw error; // only the playoff weeks can be refused here
        data = await getJson(path, "Couldn't load that defense"); // the server's default weeks
      }
    } catch (error) {
      if (id !== loading) return;
      setBusy(false);
      // Put the select back on the team still on screen, so its breakdown isn't read as this one.
      if (shown) els.select.value = shown;
      showError(error, () => showTeam(team, { push }));
      return;
    }
    if (id !== loading) return;
    setBusy(false);
    shown = team;
    renderHero(data);
    renderGroups(data.groups);
    renderUnits(data.units);
    renderAllowed(data.fantasy_allowed);
    renderUpcoming(data.upcoming);
    renderPlayoffs(data);
    els.team.hidden = false;
    document.title = `${teamName(data.summary)} Defense Breakdown`;
    remember(team);
    if (push) {
      const url = new URL(location.href);
      url.searchParams.set("team", team);
      history.replaceState(null, "", url);
    }
    renderTable();
  }

  // ---------- league table ----------

  const COLUMNS = [
    { key: "team", label: "Team", ascending: true, value: (t) => teamName(t) },
    { key: "overall_rank", label: "Groups", ascending: true, value: (t) => t.overall_rank, rank: true },
    ...GROUPS.map(([key, label]) => ({ key, label, ascending: true, value: (t) => t.group_ranks[key], rank: true })),
    { key: "points_allowed_rank", label: "Pts allowed", ascending: true, value: (t) => t.points_allowed_rank, rank: true,
      show: (t) => t.points_allowed_pg.toFixed(1) },
    { key: "dst_rank", label: "DST pts", ascending: true, value: (t) => t.dst_rank, rank: true,
      show: (t) => t.dst_ppg.toFixed(1) },
  ];

  function renderTableHead() {
    els.head.replaceChildren(...COLUMNS.map((col) => {
      const th = el("th");
      th.scope = "col";
      const button = el("button", "df-sort", col.label);
      button.type = "button";
      button.dataset.key = col.key;
      const active = sort.key === col.key;
      th.setAttribute("aria-sort", active ? (sort.ascending ? "ascending" : "descending") : "none");
      if (active) button.classList.add("is-active");
      th.append(button);
      return th;
    }));
  }

  function renderTable() {
    if (!league) return;
    renderTableHead();
    const col = COLUMNS.find((c) => c.key === sort.key) || COLUMNS[1];
    const rows = [...league.teams].sort((a, b) => {
      const x = col.value(a), y = col.value(b);
      const order = typeof x === "string" ? x.localeCompare(y) : x - y;
      return (sort.ascending ? order : -order) || a.overall_rank - b.overall_rank;
    });
    const n = league.teams.length;
    const current = els.select.value;
    els.body.replaceChildren(...rows.map((t) => {
      const tr = el("tr", t.team === current ? "is-current" : "");
      const name = el("th");
      name.scope = "row";
      const pick = el("button", "df-team-link", teamName(t));
      pick.type = "button";
      pick.dataset.team = t.team;
      if (t.team === current) pick.setAttribute("aria-current", "true");
      name.append(pick);
      tr.append(name);
      for (const c of COLUMNS.slice(1)) {
        const td = el("td");
        const rank = c.value(t);
        td.append(rankPill(rank, n, c.label));
        if (c.show) td.append(el("span", "df-cell-value", c.show(t)));
        tr.append(td);
      }
      return tr;
    }));
  }

  els.head.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-key]");
    if (!button) return;
    const col = COLUMNS.find((c) => c.key === button.dataset.key);
    sort = sort.key === col.key ? { key: col.key, ascending: !sort.ascending } : { key: col.key, ascending: col.ascending };
    renderTable();
    els.head.querySelector(`button[data-key="${col.key}"]`)?.focus();
  });

  els.body.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-team]");
    if (!button) return;
    const team = button.dataset.team;
    const opened = showTeam(team);
    els.team.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    await opened;
    // Showing the team re-renders this table, which drops focus from the clicked button:
    // move it to the team's heading, where the page just scrolled.
    if (shown === team && !els.body.contains(document.activeElement)) els.name.focus({ preventScroll: true });
  });

  els.select.addEventListener("change", () => showTeam(els.select.value));

  // ---------- best defenses this week ----------

  // DST ids on any of this profile's league rosters. Without leagues (or if they can't be
  // loaded) nothing is marked, which is the right answer for a visitor with no team.
  async function loadRostered() {
    try {
      const { leagues } = await Store.list();
      best.rostered = new Set(leagues.flatMap((league) => league.roster));
      playoffWeeks = Store.playoffWeeks(Store.activeLeague(leagues) || {});
    } catch {
      best.rostered = new Set();
    }
  }

  // The team's breakdown can open only when the league's defense stats loaded and include it.
  const hasBreakdown = (team) => Boolean(league?.teams.some((t) => t.team === team));

  function weekRow(pw, index) {
    const p = pw.player;
    const item = el("li", "df-week-row");
    item.dataset.id = p.id;
    item.append(el("span", "df-week-rank", String(index + 1)));

    const who = el("div", "df-week-who");
    let name;
    if (hasBreakdown(p.team)) {
      name = el("button", "df-team-link df-week-team", p.name);
      name.type = "button";
      name.dataset.team = p.team;
    } else {
      name = el("span", "df-week-team", p.name);
    }
    const opponent = pw.matchup ? `${pw.matchup.home ? "vs" : "at"} ${pw.matchup.opponent}` : "";
    const line = el("span", "df-week-opp", opponent);
    const chip = el("span", "chip chip-easy df-week-yours", "On your team");
    chip.hidden = !best.rostered.has(p.id);
    const meta = el("div", "df-week-meta");
    meta.append(line, chip);
    const nameRow = el("div", "df-week-name");
    nameRow.append(avatar({ name: p.name, team: p.team, position: "DST" }, "sm"), name);
    who.append(nameRow, meta);

    const proj = el("div", "df-game-proj");
    proj.append(el("span", "df-game-points", pw.projection.toFixed(1)),
                el("span", "df-game-rank", `${pw.floor.toFixed(0)}–${pw.ceiling.toFixed(0)} range`));
    const side = el("div", "df-week-side");
    side.append(proj, Flags.button(p, { compact: true }));
    item.append(who, side);

    const reasons = pw.reasons.filter((r) => r.kind !== "projection" || r.effect !== "neutral").slice(0, WEEK_REASONS);
    if (reasons.length) {
      const list = el("ul", "df-game-factors");
      for (const r of reasons) list.append(el("li", r.effect === "plus" ? "is-plus" : r.effect === "minus" ? "is-minus" : "", r.text));
      item.append(list);
    }
    return item;
  }

  function renderWeek() {
    const data = best.data;
    if (!data) return;
    const rows = best.all ? data.defenses : data.defenses.slice(0, WEEK_SHOWN);
    els.weekList.replaceChildren(...(rows.length
      ? rows.map(weekRow)
      : [el("li", "df-empty", `No defenses left to play in week ${data.week}.`)]));
    const hidden = data.defenses.length - WEEK_SHOWN;
    els.weekMore.hidden = hidden <= 0;
    els.weekMore.textContent = best.all ? "Show fewer" : `Show all ${data.defenses.length}`;
    els.weekMore.setAttribute("aria-expanded", String(best.all));
    const extra = [];
    if (data.played.length) {
      const scored = (pw) => (pw.actual_points == null ? "no score yet" : `${pw.actual_points.toFixed(0)} pts`);
      extra.push(`Already final: ${data.played.map((pw) => `${pw.player.team} ${scored(pw)}`).join(", ")}.`);
    }
    if (data.on_bye.length) extra.push(`On bye: ${data.on_bye.join(", ")}.`);
    els.weekExtra.textContent = extra.join(" ");
    els.weekExtra.hidden = !extra.length;
  }

  // Another tab changed the leagues: update the markers in place, so focus stays put.
  function markRostered() {
    for (const row of els.weekList.querySelectorAll(".df-week-row")) {
      row.querySelector(".df-week-yours").hidden = !best.rostered.has(row.dataset.id);
    }
  }

  // A short line for screen readers, instead of reading out the whole list.
  function announceWeek() {
    const data = best.data;
    const top = data.defenses[0];
    els.weekStatus.textContent = top
      ? `Week ${data.week}: ${data.defenses.length} defense${data.defenses.length === 1 ? "" : "s"} still to play, ${top.player.name} ranked first.`
      : `Week ${data.week}: no defenses left to play.`;
  }

  async function showWeek(week) {
    const id = ++best.loading;
    els.weekError.hidden = true;
    els.weekList.setAttribute("aria-busy", "true");
    let data;
    try {
      const query = week ? `?week=${encodeURIComponent(week)}` : "";
      data = await getJson(`/defenses/week${query}`, "Couldn't rank this week's defenses");
    } catch (error) {
      if (id !== best.loading) return;
      els.weekList.removeAttribute("aria-busy");
      els.weekError.hidden = false;
      els.weekError.replaceChildren(errorBlock(error, () => showWeek(week)));
      if (best.data) els.weekSelect.value = String(best.data.week);
      return;
    }
    if (id !== best.loading) return;
    els.weekList.removeAttribute("aria-busy");
    best.data = data;
    els.weekSelect.value = String(data.week);
    renderWeek();
    announceWeek();
  }

  async function startWeek() {
    els.week.hidden = false;
    const [meta] = await Promise.all([loadMeta(), leaguesLoaded, Flags.load().catch(() => null)]);
    const [first, last] = meta?.weeks || [];
    const current = meta?.current_week;
    if (first && last && current) {
      const weeks = [];
      for (let w = Math.max(first, current); w <= last; w += 1) weeks.push(w);
      els.weekSelect.replaceChildren(...weeks.map((w) => {
        const option = el("option", null, `Week ${w}`);
        option.value = String(w);
        return option;
      }));
      els.weekSelect.disabled = weeks.length < 2;
    }
    await showWeek(null);
  }

  els.weekSelect.addEventListener("change", () => showWeek(Number(els.weekSelect.value)));
  els.weekMore.addEventListener("click", () => {
    best.all = !best.all;
    renderWeek();
  });
  els.weekList.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-team]");
    if (!button || !hasBreakdown(button.dataset.team)) return;
    const team = button.dataset.team;
    const opened = showTeam(team);
    els.team.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    await opened;
    // Move focus to the breakdown it opened, unless the reader has moved on since.
    const still = document.activeElement === button || document.activeElement === document.body;
    if (shown === team && still) els.name.focus({ preventScroll: true });
  });
  Store.onChange(async () => {
    const before = playoffWeeks.join("-");
    await loadRostered();
    markRostered();
    // The active league's playoff weeks changed (on My team, in another tab): reload them.
    if (shown && playoffWeeks.join("-") !== before) showTeam(shown, { push: false });
  });

  // ---------- start ----------

  async function start() {
    showError(null);
    try {
      league = await getJson("/defenses", "Couldn't load defenses");
    } catch (error) {
      els.select.replaceChildren(el("option", null, "No data"));
      showError(error, start);
      return;
    }
    els.status.textContent = `${league.season} season through week ${league.through_week}.`;
    const byName = [...league.teams].sort((a, b) => teamName(a).localeCompare(teamName(b)));
    els.select.replaceChildren(...byName.map((t) => {
      const option = el("option", null, teamName(t));
      option.value = t.team;
      return option;
    }));
    els.select.disabled = false;
    els.league.hidden = false;
    renderWeek(); // team names in the week's list can open breakdowns now
    const known = new Set(league.teams.map((t) => t.team));
    const asked = (new URLSearchParams(location.search).get("team") || "").toUpperCase();
    const team = [asked, recalled()].find((t) => t && known.has(t)) || league.teams[0].team;
    await showTeam(team, { push: Boolean(asked) });
  }

  startWeek();
  start();
})();
