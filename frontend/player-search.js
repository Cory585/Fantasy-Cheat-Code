"use strict";

// Shared helpers used across the site: requests and error messages, player avatars, and a
// player search combobox.
// Exposes `window.PlayerUI`. Player names come from outside providers, so everything
// here inserts them as text, never as markup.

window.PlayerUI = (() => {
  const POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"];
  const MAX_RESULTS = 25;
  const ESPN_LOGO_CODES = { WAS: "wsh" };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  // An SVG element with attributes (and text, as text), for the hand-drawn charts.
  const SVG_NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text != null) node.textContent = text;
    return node;
  }

  // ---------- Requests and errors ----------
  // Every page turns a failed request into the same kind of plain-language message, and
  // shows it in the same error block with a "Try again" button (errorBlock below).

  const OFFLINE_MESSAGE = "Couldn't reach the server. Check your connection, then try again.";
  const MAX_RETRY_WAIT = 120; // seconds; a longer Retry-After is capped

  // An error whose message can be shown to the person as is. `retryAfter` is the number of
  // seconds to wait before trying again (from a 429's Retry-After), or 0.
  class RequestError extends Error {
    constructor(message, { status = 0, retryAfter = 0 } = {}) {
      super(message);
      this.status = status;
      this.retryAfter = retryAfter;
    }
  }

  // fetch() that turns network failures into a plain-language error.
  async function request(url, options) {
    try {
      return await fetch(url, options);
    } catch {
      throw new RequestError(OFFLINE_MESSAGE);
    }
  }

  // Retry-After is either seconds or an HTTP date.
  function retryAfterSeconds(response) {
    const value = response.headers.get("Retry-After");
    if (!value) return 0;
    let seconds = Number(value);
    if (!Number.isFinite(seconds)) {
      const date = Date.parse(value);
      seconds = Number.isNaN(date) ? 0 : (date - Date.now()) / 1000;
    }
    return Math.min(Math.max(Math.ceil(seconds), 0), MAX_RETRY_WAIT);
  }

  // FastAPI's `detail`: a sentence, or (for invalid input) a list of {msg}.
  function detailText(body) {
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail)) {
      const messages = body.detail.map((d) => d?.msg).filter((m) => typeof m === "string");
      if (messages.length) return messages.join("; ");
    }
    return null;
  }

  // A response that wasn't ok, as a RequestError. `what` says what failed ("Couldn't load
  // tiers") for when the server gives no reason of its own.
  async function responseError(response, what = "Something went wrong") {
    if (response.status === 429) {
      const wait = retryAfterSeconds(response);
      const when = wait ? `in ${wait} second${wait === 1 ? "" : "s"}` : "in a moment";
      return new RequestError(`Too many requests just now. Try again ${when}.`, { status: 429, retryAfter: wait });
    }
    let body = null;
    try {
      body = await response.json();
    } catch {
      // not JSON
    }
    const reason = detailText(body);
    if (reason) return new RequestError(reason, { status: response.status });
    const tail = response.status >= 500 ? "Something went wrong on our end. Try again in a moment." : "Try again in a moment.";
    return new RequestError(`${what}. ${tail}`, { status: response.status });
  }

  async function errorMessage(response, what) {
    return (await responseError(response, what)).message;
  }

  // GET (or `options`) a URL and return its JSON, or throw a RequestError to show the person.
  async function getJson(url, what, options) {
    const response = await request(url, options);
    if (!response.ok) throw await responseError(response, what);
    try {
      return await response.json();
    } catch {
      throw new RequestError("The server sent a response this page couldn't read. Try again in a moment.");
    }
  }

  // Any thrown value as a message for the person: RequestErrors (and our own Errors) are
  // already worded for them; anything else is a bug, so say something generic.
  function messageOf(error) {
    if (error instanceof RequestError) return error.message;
    if (error instanceof TypeError || !error?.message) return "Something went wrong. Try again in a moment.";
    return error.message;
  }

  /**
   * The error block every page uses: the message, and a "Try again" button that calls
   * `retry` (left out when there's nothing to retry). After a 429 the button counts down
   * the Retry-After wait before it can be pressed. `tag` is "li" inside a list.
   */
  function errorBlock(error, retry, { tag = "div" } = {}) {
    const block = el(tag, "error-block");
    const text = el("p", "error-block-text", typeof error === "string" ? error : messageOf(error));
    // The message itself is the alert, so it's announced inside a list (tag "li") too, where
    // the item can't take the role.
    text.setAttribute("role", "alert");
    block.append(text);
    if (!retry) return block;
    const button = el("button", "btn btn-quiet btn-small error-block-retry", "Try again");
    button.type = "button";
    button.addEventListener("click", () => {
      button.disabled = true;
      retry();
    });
    if (error?.retryAfter) countdown(button, error.retryAfter);
    block.append(button);
    return block;
  }

  /**
   * Keep a "Try again" button disabled for `seconds`, counting down on its label (after a 429,
   * so it can't outpace the server's limit). Returns a function that stops the countdown
   * early; it also stops if the button is removed from the page.
   */
  function countdown(button, seconds) {
    let wait = Math.ceil(seconds);
    const tick = () => {
      button.textContent = wait > 0 ? `Try again in ${wait}s` : "Try again";
      button.disabled = wait > 0;
      wait -= 1;
    };
    tick();
    const timer = setInterval(() => {
      if (wait < 0 || !button.isConnected) clearInterval(timer);
      else tick();
    }, 1000);
    return () => clearInterval(timer);
  }

  // The player pool as a Map by id. One request per page, shared by every caller (the page
  // and backdrop.js's portrait); each caller gets its own Map. A failure is retried next call.
  let playersRequest = null;
  async function loadPlayers() {
    if (!playersRequest) {
      playersRequest = getJson("/players", "Couldn't load players");
      playersRequest.catch(() => {
        playersRequest = null;
      });
    }
    const players = await playersRequest;
    return new Map(players.map((p) => [p.id, p]));
  }

  // /meta (data source, weeks, current week), or null if it can't be loaded: it's never
  // essential. One request per page, shared by every caller; a failure is retried next call.
  let metaRequest = null;
  function loadMeta() {
    if (!metaRequest) {
      metaRequest = (async () => {
        try {
          const response = await request("/meta");
          return response.ok ? await response.json() : null;
        } catch {
          return null;
        }
      })();
      metaRequest.then((meta) => {
        if (!meta) metaRequest = null;
      });
    }
    return metaRequest;
  }

  // What's wrong with the data, if anything: the API serves its built-in sample players, or
  // synced projections that have gone stale (`stale`, with the week they were synced in).
  function dataWarning(meta) {
    if (!meta) return null;
    if (meta.source !== "synced") return "Showing sample players, not real projections.";
    if (meta.stale) {
      return Number.isInteger(meta.synced_week)
        ? `Projections were last updated in week ${meta.synced_week}, so they may be out of date.`
        : "Projections haven't been updated recently, so they may be out of date.";
    }
    return null;
  }

  // A note under the page title when dataWarning has something to say, then a "Data" list of
  // when each source was last updated (dataSources). Call it as the page starts: the empty live
  // region goes in right away and the warning is filled in once /meta arrives (the page's own
  // loadMeta shares the request), so screen readers announce it.
  async function noteDataStatus() {
    const title = document.querySelector(".masthead-title");
    if (!title || title.querySelector(".data-notice")) return;
    const note = el("p", "data-status data-notice");
    note.setAttribute("role", "status");
    (title.querySelector(".lede") || title.lastElementChild).after(note);
    const meta = await loadMeta();
    note.textContent = dataWarning(meta) || "";
    const sources = dataSources(meta);
    if (sources) note.after(sources);
    if (meta?.refreshing) followRefresh(note, meta);
  }

  // The server is updating its data in the background (opening a page on old data starts it):
  // says so, then offers a reload once there's something new. The page isn't reloaded for the
  // person, who may be halfway through a trade. If nothing new came, the note goes back to what
  // it said before.
  const REFRESH_POLL_MS = 5000;
  const REFRESH_POLLS = 60; // about 5 minutes, then stop asking
  const dataVersion = (meta) => JSON.stringify([meta.source, meta.synced_at, meta.data]);
  async function followRefresh(note, before) {
    const warning = dataWarning(before);
    note.textContent = [warning, "Getting the latest data now."].filter(Boolean).join(" ");
    for (let i = 0; i < REFRESH_POLLS; i++) {
      await new Promise((resolve) => setTimeout(resolve, REFRESH_POLL_MS));
      let meta = null;
      try {
        const response = await request("/meta");
        meta = response.ok ? await response.json() : null;
      } catch {
        // offline for a moment: ask again
      }
      if (!meta || meta.refreshing) continue;
      if (dataVersion(meta) === dataVersion(before)) break;
      const reload = el("button", "btn btn-quiet btn-small data-reload", "Reload");
      reload.type = "button";
      reload.addEventListener("click", () => location.reload());
      note.replaceChildren("Newer data is ready. ", reload);
      return;
    }
    note.textContent = warning || "";
  }

  // Each source with when it was last updated: projections (the sync), the injury report (and
  // its latest week), forecasts, then every other collected dataset. A disclosure, so it costs
  // one line until opened. Anything out of date says so in words, not only in color. Null with
  // nothing to list (sample data).
  function dataSources(meta) {
    if (!meta || meta.source !== "synced") return null;
    const data = meta.data || {};
    const rows = [];
    // A row only when its time can be read.
    const add = (label, verb, iso, extra = "", warn = false) => {
      const when = formatWhen(iso);
      if (when) rows.push({ label, text: `${verb} ${when}${extra}`, warn });
    };
    const synced = Number.isInteger(meta.synced_week) ? ` (week ${meta.synced_week}, may be out of date)` : " (may be out of date)";
    add("Projections and players", "synced", meta.synced_at, meta.stale ? synced : "", meta.stale);
    const report = data.injury_report;
    if (report) {
      const week = report.latest_week != null ? `, through week ${report.latest_week}` : "";
      add("Injury report", "collected", report.collected_at,
        `${week}${report.stale ? " (more than 2 days ago)" : ""}`, report.stale);
    }
    add("Weather forecasts", "made", data.weather_at);
    for (const set of data.datasets || []) {
      if (set.dataset === "injuries" || set.dataset === "weather") continue; // listed above
      add(set.label, "collected", set.collected_at);
    }
    if (!rows.length) return null;
    const details = el("details", "data-sources");
    const summary = el("summary", null, "Data");
    if (rows.some((r) => r.warn)) summary.append(el("span", "data-sources-warn", " (some out of date)"));
    const list = el("ul", "data-sources-list");
    for (const row of rows) {
      const item = el("li", row.warn ? "is-stale" : null);
      item.append(el("span", "data-sources-label", `${row.label}: `), row.text);
      list.append(item);
    }
    details.append(summary, list);
    return details;
  }

  // ---------- Dates ----------

  // When something happened, in the viewer's time zone: "today 3:10 pm", "yesterday 9:05 am",
  // "Wed 3:10 pm" within the past week, else "Nov 12" (and for future times). "" for a missing
  // or unreadable time, so callers can leave the line out.
  function formatWhen(iso, now = new Date()) {
    const when = iso ? new Date(iso) : null;
    if (!when || Number.isNaN(when.getTime())) return "";
    const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const daysAgo = Math.round((midnight(now) - midnight(when)) / 86400000);
    const time = when.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }).toLowerCase();
    if (daysAgo === 0) return `today ${time}`;
    if (daysAgo === 1) return `yesterday ${time}`;
    if (daysAgo > 1 && daysAgo < 7) return `${when.toLocaleDateString(undefined, { weekday: "short" })} ${time}`;
    return when.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  // ---------- Games ----------

  // "vs KC · O/U 51.5": who a player plays (`home` true = at home), and the Vegas total if known.
  function matchupText(opponent, home, environment = null) {
    if (!opponent) return "";
    const parts = [`${home ? "vs" : "at"} ${opponent}`];
    if (environment && environment.total != null) parts.push(`O/U ${environment.total}`);
    return parts.join(" · ");
  }

  // Drawn icons for game badges (never emoji), in a 16x16 box, stroked in currentColor.
  const BADGE_ICONS = {
    wind: ["M2 6h8a2 2 0 1 0-2-2", "M2 10h11a2 2 0 1 1-2 2", "M2 8h5"],
    rain: ["M4 9a3 3 0 0 1 .5-6 4 4 0 0 1 7.5 1.5A2.5 2.5 0 0 1 12 9z", "M5 11.5l-1 2", "M8.5 11.5l-1 2", "M12 11.5l-1 2"],
    snow: ["M8 2v12", "M2.8 5l10.4 6", "M2.8 11l10.4-6", "M6.5 3l1.5 1 1.5-1", "M6.5 13l1.5-1 1.5 1"],
    dome: ["M2 13h12", "M3 13V9a5 5 0 0 1 10 0v4", "M8 4v9"],
  };

  // A game's weather and dome badges (from a matchup's `environment`), each an icon plus its
  // text, with what it means in a tooltip and for screen readers. Null when there are none.
  function gameBadges(environment) {
    if (!environment || !environment.badges || !environment.badges.length) return null;
    const list = el("ul", "game-badges");
    list.setAttribute("aria-label", "Game conditions");
    for (const badge of environment.badges) {
      const item = el("li", `game-badge badge-${badge.kind}`);
      item.title = badge.detail;
      const icon = svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true", focusable: "false", class: "game-badge-icon" });
      for (const d of BADGE_ICONS[badge.kind] || []) icon.append(svg("path", { d }));
      item.append(icon, el("span", null, badge.label), el("span", "visually-hidden", `: ${badge.detail}`));
      list.append(item);
    }
    return list;
  }

  // ---------- Weekly charts ----------

  /**
   * A bar per week, from /players/{id}/usage `weeks`. Weeks without a game for the player or
   * on bye are gaps marked "Out" or "Bye", never zero bars, and a week with no number (say,
   * no snap counts yet) is a gap marked "–".
   *   title    the caption, e.g. "Snap share" (or a player's name, under a measure's heading)
   *   label    what screen readers hear it as (default: title), e.g. "Jahmyr Gibbs, snap share"
   *   value    (week) => number or null
   *   format   (number) => text, e.g. 72%
   *   max      the top of the scale (default: the highest value), so charts can share one
   * Returns a <figure>, with the values in its label for screen readers.
   */
  function weeklyChart({ weeks, title, label = title, value, format = (v) => String(v), max = null }) {
    const values = weeks.map((w) => (w.status === "played" ? value(w) : null));
    const top = max ?? Math.max(...values.filter((v) => v != null), 0);
    const barWidth = 22;
    const gap = 6;
    // Drawn in viewBox units and scaled to fit, so a long season would shrink its text: the
    // chart grows taller and its text larger with the weeks, keeping both readable.
    const scale = Math.max(1, weeks.length / 8);
    const height = 120 * scale;
    const headroom = 16 * scale;
    const footer = 30 * scale;
    const weekSize = 9 * scale;
    const gapSize = 8 * scale;
    const width = Math.max(weeks.length * (barWidth + gap), barWidth + gap);
    const describe = (w, v) => {
      if (w.status === "bye") return `week ${w.week} bye`;
      if (w.status === "missed") return `week ${w.week} out`;
      return `week ${w.week} ${v == null ? "no data" : format(v)}`;
    };
    const chart = svg("svg", {
      viewBox: `0 0 ${width} ${height}`, class: "weekly-chart", role: "img",
      "aria-label": `${label} by week: ${weeks.map((w, i) => describe(w, values[i])).join(", ")}`,
    });
    chart.style.maxWidth = `${width * 1.6}px`;
    const base = height - footer;
    chart.append(svg("line", { x1: 0, x2: width, y1: base, y2: base, class: "baseline" }));
    weeks.forEach((w, i) => {
      const x = i * (barWidth + gap) + gap / 2;
      const center = x + barWidth / 2;
      const v = values[i];
      const group = svg("g", { class: `weekly-bar is-${w.status}` });
      group.append(svg("title", {}, describe(w, v).replace(/^week/, "Week")));
      if (v != null && top > 0) {
        const barHeight = Math.max(((base - headroom) * v) / top, v > 0 ? 2 : 0);
        group.append(svg("rect", { x, y: base - barHeight, width: barWidth, height: barHeight, rx: 2 }));
      } else {
        const mark = w.status === "bye" ? "Bye" : w.status === "missed" ? "Out" : "–";
        group.append(svg("text", {
          x: center, y: base - 4 * scale, "text-anchor": "middle", class: "weekly-gap", "font-size": gapSize,
        }, mark));
      }
      group.append(svg("text", {
        x: center, y: base + 14 * scale, "text-anchor": "middle", class: "weekly-week", "font-size": weekSize,
      }, String(w.week)));
      chart.append(group);
    });
    const figure = el("figure", "weekly-figure");
    const caption = el("figcaption", null, title);
    const latest = [...values].reverse().find((v) => v != null);
    if (latest != null) caption.append(el("span", "weekly-latest", ` · latest ${format(latest)}`));
    figure.append(caption, chart);
    return figure;
  }

  const percent = (share) => `${Math.round(share * 100)}%`;

  function teamLogoUrl(team) {
    const code = (ESPN_LOGO_CODES[team] || team).toLowerCase();
    return `https://a.espncdn.com/combiner/i?img=/i/teamlogos/nfl/500/${code}.png&w=80&h=80`;
  }

  function headshotUrl(player) {
    if (player.position === "DST") return teamLogoUrl(player.team);
    if (!player.espn_id) return null;
    return `https://a.espncdn.com/combiner/i?img=/i/headshots/nfl/players/full/${player.espn_id}.png&w=96&h=70`;
  }

  // Headshot (or team logo for defenses), falling back to initials if the image is missing.
  function avatar(player, size = "md") {
    const wrap = el("span", `avatar avatar-${size}`);
    wrap.setAttribute("aria-hidden", "true");
    const initials = player.name.split(" ").map((w) => w[0]).join("").slice(0, 2);
    const url = headshotUrl(player);
    if (!url) {
      wrap.textContent = initials;
      return wrap;
    }
    const img = document.createElement("img");
    img.src = url;
    img.alt = "";
    img.loading = "lazy";
    img.addEventListener("error", () => {
      img.remove();
      wrap.textContent = initials;
    });
    wrap.append(img);
    return wrap;
  }

  // Copy text to the clipboard and say whether it worked. The Clipboard API needs a secure
  // context and permission, so fall back to the older copy command before giving up.
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // try the fallback below
    }
    const focused = document.activeElement;
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    area.remove();
    focused?.focus?.();
    return copied;
  }

  // 1st, 2nd, 3rd, 4th... 11th, 12th, 13th, 21st.
  function ordinal(n) {
    const s = ["th", "st", "nd", "rd"];
    const v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }

  // "1 player", "2 players".
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  const profileUrl = (id) => `/player/?id=${encodeURIComponent(id)}`;

  function normalize(text) {
    return text.toLowerCase().normalize("NFD").replace(/[^a-z0-9 ]/g, "");
  }

  // Each team's city and nickname, so "lions" or "detroit" finds Detroit's players.
  const TEAM_NAMES = {
    ARI: "Arizona Cardinals", ATL: "Atlanta Falcons", BAL: "Baltimore Ravens", BUF: "Buffalo Bills",
    CAR: "Carolina Panthers", CHI: "Chicago Bears", CIN: "Cincinnati Bengals", CLE: "Cleveland Browns",
    DAL: "Dallas Cowboys", DEN: "Denver Broncos", DET: "Detroit Lions", GB: "Green Bay Packers",
    HOU: "Houston Texans", IND: "Indianapolis Colts", JAX: "Jacksonville Jaguars", KC: "Kansas City Chiefs",
    LAC: "Los Angeles Chargers", LAR: "Los Angeles Rams", LV: "Las Vegas Raiders", MIA: "Miami Dolphins",
    MIN: "Minnesota Vikings", NE: "New England Patriots", NO: "New Orleans Saints", NYG: "New York Giants",
    NYJ: "New York Jets", PHI: "Philadelphia Eagles", PIT: "Pittsburgh Steelers", SEA: "Seattle Seahawks",
    SF: "San Francisco 49ers", TB: "Tampa Bay Buccaneers", TEN: "Tennessee Titans", WAS: "Washington Commanders",
  };
  const TEAM_WORDS = Object.fromEntries(
    Object.entries(TEAM_NAMES).map(([code, name]) => [code, normalize(name).split(" ")]),
  );
  // Other ways of typing a position.
  const POSITION_ALIASES = { def: "DST", dst: "DST", defense: "DST", pk: "K", kicker: "K" };

  // Whether one typed word fits the player: part of their name, their team's code, the start
  // of their team's city or nickname, their position, or part of their college.
  function wordMatches(player, word) {
    if (normalize(player.name).includes(word)) return true;
    if (player.team && player.team.toLowerCase() === word) return true;
    if (word.length >= 3 && (TEAM_WORDS[player.team] || []).some((w) => w.startsWith(word))) return true;
    if ((POSITION_ALIASES[word] || word.toUpperCase()) === player.position) return true;
    return word.length >= 3 && player.college != null && normalize(player.college).includes(word);
  }

  /**
   * Whether a player fits a search, e.g. "jefferson", "det wr", "lions", "alabama rb": every
   * word must fit their name, team (code, city, or nickname), position, or college.
   */
  const queryWords = (query) => normalize(query).split(" ").filter(Boolean);

  function matchesQuery(player, query) {
    return queryWords(query).every((word) => wordMatches(player, word));
  }

  // Whether every word is in the player's name: those results go first, so "brown" lists the
  // Browns behind players named Brown.
  function nameMatches(player, query) {
    const name = normalize(player.name);
    return queryWords(query).every((word) => name.includes(word));
  }

  // Whether some word only fits the player's college, so the result can say why it's there.
  function matchedOnCollege(player, query) {
    if (player.college == null) return false;
    const other = { ...player, college: null };
    return queryWords(query).some((word) => !wordMatches(other, word) && wordMatches(player, word));
  }

  /**
   * A combobox that searches players by name, team, position, or college (see matchesQuery).
   *   input, list:  the <input role="combobox"> and its <ul role="listbox">
   *   players():    Map or array of players to search
   *   allowed(p):   whether a player can be picked (e.g. eligible and not already chosen)
   *   onPick(p):    called with the chosen player
   *   full():       optional; a message to show instead of results when nothing more can be added
   *   limit:        optional; how many results to show at most
   */
  function createSearch({ input, list, players, allowed = () => true, onPick, full = () => null, limit = MAX_RESULTS }) {
    const state = { active: -1, results: [], open: false };
    const idPrefix = `${list.id || "results"}-opt`;

    function search() {
      const q = input.value.trim();
      const byName = (p) => (q && nameMatches(p, q) ? 0 : 1);
      return [...players().values()]
        .filter(allowed)
        .filter((p) => !q || matchesQuery(p, q))
        .sort((x, y) => byName(x) - byName(y) || y.ros_projection - x.ros_projection)
        .slice(0, limit);
    }

    function option(player, index) {
      const item = el("li", "search-option");
      item.id = `${idPrefix}-${index}`;
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", String(index === state.active));
      const text = el("span", "search-option-text");
      text.append(
        el("span", "search-option-name", player.name),
        el("span", "search-option-meta", [player.position, player.team, player.injury_status,
          matchedOnCollege(player, input.value) ? player.college : null].filter(Boolean).join(", ")),
      );
      item.append(avatar(player, "sm"), text, el("span", "search-option-proj", player.ros_projection.toFixed(1)));
      // mousedown (not click) so the input doesn't blur and close the list first.
      item.addEventListener("mousedown", (event) => {
        event.preventDefault();
        pick(player);
      });
      return item;
    }

    function render() {
      state.results = search();
      if (state.active >= state.results.length) state.active = state.results.length - 1;
      const show = state.open && document.activeElement === input;
      list.hidden = !show;
      input.setAttribute("aria-expanded", String(show));
      input.removeAttribute("aria-activedescendant");
      if (!show) return;
      const fullMessage = full();
      if (fullMessage) {
        list.replaceChildren(el("li", "search-empty", fullMessage));
        return;
      }
      if (state.results.length === 0) {
        const query = input.value.trim();
        list.replaceChildren(el("li", "search-empty", query ? `No players match "${query}".` : "No players left to add."));
        return;
      }
      list.replaceChildren(...state.results.map(option));
      if (state.active >= 0) {
        input.setAttribute("aria-activedescendant", `${idPrefix}-${state.active}`);
        list.children[state.active]?.scrollIntoView({ block: "nearest" });
      }
    }

    function setOpen(open) {
      state.open = open;
      if (!open) state.active = -1;
      render();
    }

    function pick(player) {
      input.value = "";
      onPick(player);
      state.active = -1;
      render();
    }

    input.addEventListener("input", () => {
      // Highlight the first match while typing, so Enter visibly picks it.
      state.active = input.value.trim() ? 0 : -1;
      setOpen(true);
    });
    input.addEventListener("click", () => setOpen(true));
    input.addEventListener("blur", () => setOpen(false));
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!state.open) {
          state.open = true;
          render();
        }
        const total = state.results.length;
        const step = event.key === "ArrowDown" ? 1 : -1;
        state.active = total ? (state.active + step + total) % total : -1;
        if (event.key === "ArrowUp" && state.active === -1) state.active = total - 1;
        render();
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (full()) return;
        // Search again: the players may have arrived since the list was last drawn.
        state.results = search();
        // With nothing typed and no option highlighted, Enter picks nothing (rather than the
        // top-projected player).
        const index = state.active >= 0 ? state.active : input.value.trim() ? 0 : -1;
        const choice = state.results[index];
        if (choice) pick(choice);
      } else if (event.key === "Escape" && state.open) {
        event.preventDefault();
        setOpen(false);
      }
    });

    return { render, setOpen };
  }

  return {
    POSITIONS, el, svg, ordinal, plural, request, RequestError, responseError, errorMessage, getJson, messageOf, errorBlock, countdown,
    loadPlayers, loadMeta, noteDataStatus, copyText, avatar, profileUrl, createSearch, matchesQuery, normalize, TEAM_NAMES,
    matchupText, gameBadges, formatWhen, dataSources,
    weeklyChart, percent,
  };
})();
