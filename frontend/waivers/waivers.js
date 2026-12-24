"use strict";

// Waiver wire: the best players on none of this profile's league rosters, from /waivers, each
// with its pickup score and reasons, in tiers, and the bench player to drop from the chosen
// league. An imported league with a waiver order also shows each claim's chance.
// Filters live in the URL (/waivers/?h=week&pos=RB&teams=10). Names come from outside
// providers, so they're always inserted as text.

(() => {
  const { el, plural, ordinal, profileUrl, errorBlock, noteDataStatus, formatWhen } = window.PlayerUI;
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
    heading: $("pickups-heading"),
    dropHeading: $("drop-heading"),
  };
  const HORIZONS = ["ros", "week"];
  const POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"];
  const TEAM_OPTIONS = [8, 10, 12, 14, 16];
  const REASONS_SHOWN = 4;

  const state = {
    horizon: "ros", pos: "", show: "all", teams: null, // teams: null follows the league (12 without one)
    leagues: [], league: null, leaguesFailed: false, report: null, flagsFailed: false,
  };
  let requestId = 0;

  const signed = (n) => `${n >= 0 ? "+" : "−"}${fmt(Math.abs(n))}`;
  const fmt = (n) => (Math.round(n * 10) / 10).toLocaleString(undefined, { maximumFractionDigits: 1 });

  // ---------- URL ----------

  function readUrl() {
    const params = new URLSearchParams(location.search);
    state.horizon = HORIZONS.includes(params.get("h")) ? params.get("h") : "ros";
    const pos = (params.get("pos") || "").toUpperCase();
    state.pos = POSITIONS.includes(pos) ? pos : "";
    const teams = Number(params.get("teams"));
    state.teams = TEAM_OPTIONS.includes(teams) ? teams : null;
    state.show = params.get("show") === "flagged" ? "flagged" : "all";
  }

  function writeUrl() {
    const params = new URLSearchParams();
    if (state.horizon !== "ros") params.set("h", state.horizon);
    if (state.pos) params.set("pos", state.pos);
    if (state.teams) params.set("teams", state.teams);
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
    showTeams(state.teams || state.report?.teams || 12);
  }

  // The league size shown: the one asked for, or the league's (as imported), which may not be
  // one of the usual sizes.
  function showTeams(count) {
    if (![...els.teams.options].some((option) => Number(option.value) === count)) {
      const option = el("option", null, `${count} teams`);
      option.value = String(count);
      els.teams.append(option);
    }
    els.teams.value = String(count);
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

  // "Claim odds about 45%: 5 teams claim before you, and Them and Us are likeliest to want him."
  function claimLine(claim) {
    const line = el("p", "waiver-claim");
    if (!claim.teams_ahead) {
      line.append(el("strong", null, "First claim"), ": nobody is ahead of you in the waiver order.");
      return line;
    }
    const level = claim.chance >= 0.65 ? "good" : claim.chance >= 0.35 ? "even" : "bad";
    line.classList.add(`is-${level}`);
    const names = claim.rivals.length > 1
      ? `${claim.rivals.slice(0, -1).join(", ")} and ${claim.rivals.at(-1)}` : claim.rivals[0];
    const rivals = names ? `, and ${names} ${claim.rivals.length > 1 ? "are" : "is"} likeliest to want him` : "";
    line.append(el("strong", null, `Claim odds about ${Math.round(claim.chance * 100)}%`),
      `: ${plural(claim.teams_ahead, "team")} ${claim.teams_ahead === 1 ? "claims" : "claim"} before you${rivals}.`);
    return line;
  }

  // Rows under a heading for each tier. A tier's range is of the rows shown (Flagged hides some).
  function tierRows(candidates) {
    const nodes = [];
    let tier = null;
    for (const candidate of candidates) {
      if (candidate.tier !== tier) {
        tier = candidate.tier;
        const scores = candidates.filter((c) => c.tier === tier).map((c) => c.score);
        const [high, low] = [signed(scores[0]), signed(scores.at(-1))];
        const heading = el("li", "waiver-tier");
        heading.append(el("h3", "tier-name", `Tier ${tier}`),
          el("span", "tier-range player-meta", `${high === low ? high : `${high} to ${low}`} vs replacement`));
        nodes.push(heading);
      }
      nodes.push(row(candidate));
    }
    return nodes;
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
    text.append(reasonList(candidate.reasons));
    if (candidate.claim) text.append(claimLine(candidate.claim));
    text.append(Flags.noteLine(p));

    // The list is ranked by score (points over a replacement-level player at the position, plus
    // role bonuses), so that's the big number; the projection itself is underneath.
    const side = el("div", "flagged-side waiver-side");
    const score = el("span", "waiver-score", signed(candidate.score));
    score.title = "Points over a replacement-level player at his position, plus bonuses for a growing role";
    score.append(el("span", "waiver-unit", " vs replacement"));
    const unit = state.report.horizon === "week" ? "pts this week" : "pts rest of season";
    side.append(score, el("span", "waiver-unit waiver-projection", `${fmt(candidate.projection)} ${unit}`));
    if (candidate.bonus > 0) side.append(el("span", "waiver-bonus", `incl. +${fmt(candidate.bonus)} for role`));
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
    // Named from the report, not the picker, which may already show the next league loading.
    const league = state.leagues.find((l) => l.id === state.report.league_id);
    els.dropHeading.textContent = league ? `Drop to make room in ${league.name}` : "Drop to make room";
    els.dropBody.replaceChildren(line, el("p", "section-note", drop.reason));
  }

  function shown() {
    const all = state.report?.candidates || [];
    return state.show === "flagged" ? all.filter((c) => Flags.has(c.player.id)) : all;
  }

  // Redrawing the list drops focus from a row's link or Flag button (unflagging in the Flagged
  // view removes the row): move it to the list's heading instead, as the Flagged page does.
  function redraw() {
    const hadFocus = els.list.contains(document.activeElement);
    render();
    if (hadFocus && !els.list.contains(document.activeElement)) els.heading.focus();
  }

  function render() {
    renderControls();
    if (!state.report) return;
    renderDrop();
    const rows = shown();
    if (rows.length) {
      els.list.replaceChildren(...tierRows(rows));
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
    const league = state.leagues.find((l) => l.id === report.league_id);
    const where = league ? league.name : "your leagues";
    const excluded = state.leaguesFailed
      ? "Your leagues couldn't be loaded, so rostered players aren't left out. Reload to try again."
      : report.excluded
      ? `${plural(report.excluded, "rostered player")} from ${where} left out.`
      : "None of your leagues has a roster yet, so nobody is left out. Add your team on My team.";
    const order = report.waiver_order;
    const place = order ? `You're ${ordinal(order.position)} of ${order.teams} in the waiver order.` : "";
    const synced = formatWhen(report.synced);
    const asOf = synced ? `Rosters${order ? " and the order" : ""} are as of ${synced}; sync the league on My team to update them.` : "";
    els.note.textContent = [excluded, place, asOf, ...report.warnings].filter(Boolean).join(" ");
    const when = report.horizon === "week" ? `week ${report.week}` : `the rest of the season from week ${report.week}`;
    els.status.textContent = `${plural(rows.length, "pickup")} for ${when}, ${report.teams}-team league.`;
  }

  async function load() {
    const id = ++requestId;
    renderControls();
    writeUrl();
    els.list.setAttribute("aria-busy", "true");
    const params = new URLSearchParams({ horizon: state.horizon });
    if (state.teams) params.set("teams", state.teams);
    if (state.pos) params.set("position", state.pos);
    if (state.league) params.set("league", state.league.id);
    let report;
    try {
      report = await Store.waivers(params);
    } catch (error) {
      if (id !== requestId) return;
      els.list.removeAttribute("aria-busy");
      state.report = null; // so a filter click can't bring back the old list over the error
      els.drop.hidden = true;
      els.list.replaceChildren(errorBlock(error, load, { tag: "li" }));
      els.status.textContent = "";
      return;
    }
    if (id !== requestId) return;
    els.list.removeAttribute("aria-busy");
    state.report = report;
    redraw();
  }

  async function loadLeagues() {
    try {
      const { leagues } = await Store.list();
      state.leagues = leagues;
      state.league = leagues.length ? Store.activeLeague(leagues) : null;
      state.leaguesFailed = false;
    } catch {
      // Without the leagues, nobody can be left out as rostered and there's no drop: say so,
      // and don't keep asking for a league that may have been removed since.
      state.leaguesFailed = true;
      state.leagues = [];
      state.league = null;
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
      redraw();
    });
    els.teams.addEventListener("change", () => {
      state.teams = Number(els.teams.value);
      load();
    });
    $("waiver-setup").addEventListener("submit", (event) => event.preventDefault());
    Flags.onChange(() => {
      state.flagsFailed = false;
      if (state.show === "flagged") redraw();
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
