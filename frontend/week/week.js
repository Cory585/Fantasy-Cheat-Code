"use strict";

// This week: one league's checklist for the week, built from the pages' existing requests.
//   1. Needs attention: starters who might not play, empty lineup spots, injured players
//      taking up roster spots.
//   2. Changed since your last visit: lineup spots whose starter changed (remembered per
//      league in this browser).
//   3. Closest calls: the lineup's tightest start/sit decisions.
//   4. Flagged players: the ones on this week's injury report, and the ones trending.
// ?league=<id> picks the league, as on the other league pages.

(() => {
  const { el, loadPlayers, loadMeta, getJson, request, errorMessage, errorBlock, profileUrl, plural, noteDataStatus } = window.PlayerUI;
  const Store = window.LeagueStore;
  const Flags = window.Flags;
  const $ = (id) => document.getElementById(id);
  const els = { main: $("week-main"), status: $("week-status"), league: $("week-league"), print: $("week-print") };
  const SEEN_KEY = "fcc.week.seen"; // {leagueId: {week, starters: {spotKey: playerId}}}
  const RISKY = { Q: "Questionable", D: "Doubtful", O: "Out", IR: "Injured reserve" };
  const RISKY_OUT = new Set(["D", "O", "IR"]);
  // A name ends a sentence without doubling its period ("Chris Godwin Jr.").
  const end = (text) => (text.endsWith(".") ? text : `${text}.`);
  const TRENDING = { trending_adds: "Trending adds", snaps_rising: "Snaps rising", hot: "Hot streak" };
  const CONFIDENCE = { confident: "Confident call", lean: "Lean", toss_up: "Toss-up" };

  const state = { leagues: [], league: null, week: null, players: new Map(), flagsFailed: false };
  let requestId = 0;

  // ---------- Remembering the last lineup (per league, in this browser) ----------

  function readSeen() {
    try {
      const value = JSON.parse(localStorage.getItem(SEEN_KEY) || "{}");
      return value && typeof value === "object" ? value : {};
    } catch {
      return {};
    }
  }

  function writeSeen(seen) {
    try {
      localStorage.setItem(SEEN_KEY, JSON.stringify(seen));
    } catch {
      // storage blocked: changes just won't be tracked
    }
  }

  // Spots are keyed by slot and how many of that slot came before it ("RB#2").
  function starterMap(lineup) {
    const counts = {};
    const out = {};
    for (const spot of lineup.lineup) {
      counts[spot.slot] = (counts[spot.slot] || 0) + 1;
      out[`${spot.slot}#${counts[spot.slot]}`] = spot.starter ? spot.starter.player.id : null;
    }
    return out;
  }

  // ---------- Sections ----------

  function section(title, note) {
    const box = el("section", "week-section");
    const id = `week-${title.toLowerCase().replace(/[^a-z]+/g, "-")}`;
    box.setAttribute("aria-labelledby", id);
    const heading = el("h2", "section-heading", title);
    heading.id = id;
    box.append(heading);
    if (note) box.append(el("p", "section-note", note));
    return box;
  }

  function playerLink(player) {
    const link = el("a", "week-player", player.name);
    link.href = profileUrl(player.id);
    return link;
  }

  // One checklist line: what's wrong, what to do, and a link to do it.
  function item(kind, parts, action) {
    const li = el("li", `week-item is-${kind}`);
    const text = el("p", "week-item-text");
    for (const part of parts) text.append(part);
    li.append(el("span", `week-mark is-${kind}`, { alert: "Act", warn: "Check", info: "Note", ok: "OK" }[kind]), text);
    if (action) li.append(action);
    return li;
  }

  function actionLink(text, href) {
    const link = el("a", "btn btn-quiet btn-small", text);
    link.href = href;
    return link;
  }

  function attention(lineup) {
    const box = section("Needs attention");
    const list = el("ul", "week-list");
    for (const spot of lineup.lineup) {
      if (!spot.starter) {
        list.append(item("alert", [`Nobody on your roster fits your ${spot.slot} spot.`],
          actionLink("Find one", `/finder/?pos=${encodeURIComponent(["FLEX", "SUPERFLEX"].includes(spot.slot) ? "" : spot.slot)}`)));
        continue;
      }
      const pw = spot.starter;
      const status = RISKY[(pw.player.injury_status || "").toUpperCase()];
      if (pw.status === "bye") {
        list.append(item("alert", [playerLink(pw.player), ` starts at ${spot.slot} but is on bye, and nobody else fits.`]));
      } else if (!status && pw.status === "upcoming" && pw.play_probability === 0) {
        list.append(item("alert", [playerLink(pw.player), ` starts at ${spot.slot} but isn't expected to play.`],
          actionLink("Find a backup", `/finder/?pos=${encodeURIComponent(pw.player.position)}`)));
      } else if (status) {
        // A backup only counts if they can play: the API's best bench option may be out too.
        const alt = spot.alternative;
        const usable = alt && alt.projection > 0 && !RISKY_OUT.has((alt.player.injury_status || "").toUpperCase());
        const swap = usable ? [` Have ${alt.player.name} ready (${alt.projection.toFixed(1)} expected).`]
          : [" Nobody healthy on your bench can fill the spot."];
        const position = ["FLEX", "SUPERFLEX"].includes(spot.slot) ? pw.player.position : spot.slot;
        list.append(item(status === "Questionable" ? "warn" : "alert",
          [playerLink(pw.player), ` starts at ${spot.slot} but is ${status.toLowerCase()}.`, ...swap],
          usable
            ? actionLink("Compare", `/start-sit/?mode=compare&p=${encodeURIComponent(pw.player.id)},${encodeURIComponent(alt.player.id)}`)
            : actionLink("Find a backup", `/finder/?pos=${encodeURIComponent(position)}`)));
      }
    }
    // Benched players who can't play this week are taking up a roster spot.
    for (const pw of lineup.bench) {
      const status = RISKY[(pw.player.injury_status || "").toUpperCase()];
      if (status === "Out" || status === "Injured reserve") {
        list.append(item("info", [playerLink(pw.player), ` (bench) is ${status.toLowerCase()}. Worth a roster spot?`]));
      }
    }
    // Anything else the lineup itself warns about.
    for (const warning of lineup.warnings || []) list.append(item("info", [end(warning)]));
    if (!list.children.length) list.append(item("ok", ["Every starter is expected to play, and every spot is filled."]));
    box.append(list);
    return box;
  }

  function changes(lineup) {
    const seen = readSeen()[state.league.id];
    const now = starterMap(lineup);
    const box = section("Changed since your last visit");
    const list = el("ul", "week-list");
    if (!seen || seen.week !== lineup.week) {
      list.append(item("info", [seen ? `First look at week ${lineup.week}: changes show here from your next visit.`
        : "Changes to your lineup show here from your next visit."]));
    } else {
      for (const [key, id] of Object.entries(now)) {
        const before = (seen.starters || {})[key];
        if (before === id || before === undefined) continue;
        const slot = key.split("#")[0];
        const name = (pid) => (pid == null ? "nobody" : state.players.get(pid)?.name || "a player no longer listed");
        list.append(item("warn", [end(`${slot}: now ${name(id)}, was ${name(before)}`)]));
      }
      if (!list.children.length) list.append(item("ok", ["Your best lineup hasn't changed."]));
    }
    box.append(list);
    return box;
  }

  function closest(lineup) {
    const box = section("Closest calls", "Where the starter and the best bench option are nearly even.");
    const list = el("ul", "week-list");
    for (const index of lineup.close_calls) {
      const spot = lineup.lineup[index];
      const pct = Math.round(spot.probability * 100);
      list.append(item("info", [`${spot.slot}: `, playerLink(spot.starter.player), ` over ${spot.alternative.player.name}`,
        ` (${CONFIDENCE[spot.confidence] || "Close"}, ${pct}% of simulated weeks).`],
      actionLink("Compare", `/start-sit/?mode=compare&p=${encodeURIComponent(spot.starter.player.id)},${
        encodeURIComponent(spot.alternative.player.id)}`)));
    }
    if (!list.children.length) list.append(item("ok", ["No close calls: every starter is a clear pick."]));
    box.append(list);
    return box;
  }

  function flagged(report, tags) {
    const missing = [report ? null : "the injury report", tags ? null : "trends"].filter(Boolean);
    const box = section("Flagged players", "Your waiver targets on this week's injury report, or trending up.");
    const list = el("ul", "week-list");
    const ids = [...Flags.ids()];
    if (state.flagsFailed) {
      list.append(item("info", ["Couldn't load your flagged players. Reload to try again."]));
      box.append(list);
      return box;
    }
    if (!ids.length) {
      const link = el("a", null, "Flag waiver targets");
      link.href = "/flagged/";
      list.append(item("info", [link, " to follow them here."]));
      box.append(list);
      return box;
    }
    const injured = new Map((report?.players || []).map((e) => [e.player_id, e]));
    for (const id of ids) {
      const player = state.players.get(id);
      if (!player) continue;
      const entry = injured.get(id);
      if (entry) {
        list.append(item(entry.new ? "warn" : "info", [playerLink(player),
          ` ${entry.new ? "is new to" : "is still on"} the injury report: ${entry.status || entry.practice || "listed"}`
          + `${entry.injury && !/^not injury related/i.test(entry.injury) ? ` (${entry.injury})` : ""}.`]));
      }
      const trends = (tags?.players[id] || []).map((t) => TRENDING[t.key]).filter(Boolean);
      if (trends.length) list.append(item("info", [playerLink(player), ` is trending: ${trends.join(", ").toLowerCase()}.`]));
    }
    if (missing.length) {
      // Don't call it all clear when the data to check against didn't load.
      list.append(item("info", [`Couldn't load ${missing.join(" or ")}, so this list may be incomplete. Reload to try again.`]));
    } else if (!list.children.length) {
      list.append(item("ok", [`None of your ${plural(ids.length, "flagged player")} is injured or trending.`]));
    }
    box.append(list);
    return box;
  }

  // ---------- Loading ----------

  function renderPicker() {
    els.league.replaceChildren(state.leagues.length ? Store.picker({
      id: "week-league-select",
      leagues: state.leagues,
      active: state.league,
      onSelect: (id) => {
        state.league = state.leagues.find((l) => l.id === id) || state.league;
        const params = new URLSearchParams({ league: state.league.id });
        history.replaceState(null, "", `${location.pathname}?${params}`);
        loadWeek();
      },
    }) : []);
  }

  function setup(message, linkText, href) {
    const box = el("div", "result-empty week-setup");
    const link = el("a", "btn btn-cta", linkText);
    link.href = href;
    box.append(el("p", null, message), link);
    els.status.textContent = "";
    els.main.replaceChildren(box);
    els.main.removeAttribute("aria-busy");
  }

  async function loadWeek() {
    const id = ++requestId;
    const league = state.league;
    if (!Store.hasTeam(league)) {
      setup(league ? `${league.name} has no players yet. Add your roster to get a checklist for the week.`
        : "Save your roster once, and this page gives you a checklist every week.",
      "Set up my team", league ? `/team/?league=${encodeURIComponent(league.id)}` : "/team/");
      return;
    }
    els.main.setAttribute("aria-busy", "true");
    const slots = Object.fromEntries(Object.entries(league.slots).filter(([, n]) => n > 0));
    let lineup;
    let report = null;
    let tags = null;
    try {
      const response = await request("/start-sit/lineup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ roster_ids: league.roster, slots, ...(state.week ? { week: state.week } : {}) }),
      });
      if (!response.ok) throw new Error(await errorMessage(response, "Couldn't set your lineup"));
      lineup = await response.json();
      // Not essential: without them, the flagged section says less.
      [report, tags] = await Promise.all([
        getJson("/injuries", "Couldn't load the injury report").catch(() => null),
        getJson("/tags", "Couldn't load tags").catch(() => null),
      ]);
    } catch (error) {
      if (id !== requestId) return;
      els.status.textContent = "";
      els.main.replaceChildren(errorBlock(error, loadWeek));
      els.main.removeAttribute("aria-busy");
      return;
    }
    if (id !== requestId) return;
    els.status.textContent = `${league.name}, week ${lineup.week}: projected ${lineup.projected_total.toFixed(1)} points.`;
    els.main.replaceChildren(attention(lineup), changes(lineup), closest(lineup), flagged(report, tags));
    els.main.removeAttribute("aria-busy");
    // Remember this lineup, so the next visit can say what changed.
    const seen = readSeen();
    seen[league.id] = { week: lineup.week, starters: starterMap(lineup) };
    writeSeen(seen);
  }

  async function init() {
    els.print.addEventListener("click", () => window.print());
    noteDataStatus();
    try {
      const [{ leagues }, players, meta, flagsLoaded] = await Promise.all([
        Store.list(), loadPlayers(), loadMeta(), Flags.load().then(() => true, () => false)]);
      state.leagues = leagues;
      state.league = Store.activeLeague(leagues);
      state.players = players;
      state.flagsFailed = !flagsLoaded;
      // A ?league= that isn't one of yours falls back to your active league: say so in the URL.
      const asked = new URLSearchParams(location.search).get("league");
      if (asked && state.league?.id !== asked) {
        history.replaceState(null, "", state.league ? `${location.pathname}?league=${encodeURIComponent(state.league.id)}` : location.pathname);
      }
      state.week = meta?.current_week ?? null;
    } catch (error) {
      els.main.replaceChildren(errorBlock(error, () => location.reload()));
      els.main.removeAttribute("aria-busy");
      return;
    }
    renderPicker();
    loadWeek();
    Store.onChange(async () => {
      try {
        const { leagues } = await Store.list();
        state.leagues = leagues;
        state.league = leagues.find((l) => l.id === state.league?.id) || Store.activeLeague(leagues);
        renderPicker();
        loadWeek();
      } catch {
        // keep showing what's there
      }
    });
  }

  init();
})();
