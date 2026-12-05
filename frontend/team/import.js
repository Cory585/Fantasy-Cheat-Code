"use strict";

// My team's import panel: bring a team in from a Sleeper or ESPN league (see
// LeagueStore.imports and app/api/league_import.py). Find the league by id (or a Sleeper
// username), pick your team from its teams, and import it into the league being edited;
// "Sync again" imports the same team once more. ESPN cookies are read from the form for each
// request and never kept. Names come from the providers, so they're always inserted as text.
//
// `TeamImport.mount(hooks)` wires up the panel and returns `{render(league)}`, which team.js
// calls whenever it shows a league. Hooks:
//   loaded()          the leagues have loaded (nothing can be imported before)
//   profile()         the profile key the leagues were loaded under
//   ensureLeague()    saves pending edits and resolves to the league's id, making one if needed
//   onImported(result)  show the imported league ({league, unmatched, mates})
//   onConflict(league)  the league was saved elsewhere since it loaded: show that copy
//   setImporting(on)    an import is (or is no longer) replacing the league: hold edits

window.TeamImport = (() => {
  const { el } = window.PlayerUI;
  const Store = window.LeagueStore;
  const $ = (id) => document.getElementById(id);
  const PROVIDERS = { sleeper: "Sleeper", espn: "ESPN" };
  const ID_PATTERNS = { sleeper: /^[0-9]{1,20}$/, espn: /^[0-9]{1,12}$/ };
  const USERNAME = /^[A-Za-z0-9_]{1,40}$/;

  function mount(hooks) {
    const els = {
      form: $("import-form"),
      provider: $("import-provider"),
      league: $("import-league"),
      season: $("import-season"),
      find: $("import-find"),
      userRow: $("import-sleeper-user"),
      username: $("import-username"),
      lookup: $("import-lookup"),
      leagues: $("import-leagues"),
      private: $("import-private"),
      s2: $("import-s2"),
      swid: $("import-swid"),
      choose: $("import-choose"),
      team: $("import-team"),
      teamLabel: $("import-team-label"),
      run: $("import-run"),
      status: $("import-status"),
      synced: $("import-synced"),
      source: $("import-source"),
      sync: $("import-sync"),
      unmatched: $("import-unmatched"),
      unmatchedSummary: $("import-unmatched-summary"),
      unmatchedList: $("import-unmatched-list"),
    };
    let current = null; // the league shown on the page
    let preview = null; // the league found by "Find teams": {provider, league_id, season, name, teams}
    let busy = false;

    function status(message, isError = false) {
      els.status.textContent = message;
      els.status.classList.toggle("is-error", isError);
    }

    function setBusy(value) {
      busy = value;
      const off = busy || !hooks.loaded();
      for (const button of [els.find, els.lookup, els.run, els.sync, ...els.leagues.querySelectorAll("button")]) {
        button.disabled = off;
      }
      els.form.setAttribute("aria-busy", String(busy));
    }

    // Both cookies, trimmed, or neither (a public league). Undefined when only one is filled in.
    function cookies() {
      const espn_s2 = els.s2.value.trim();
      const swid = els.swid.value.trim();
      if (!espn_s2 && !swid) return {};
      if (!espn_s2 || !swid) return undefined;
      return { espn_s2, swid };
    }

    // The season typed in, or undefined for the current one.
    function season() {
      const year = Number(els.season.value);
      return Number.isInteger(year) && year >= 2018 && year <= 2100 ? year : undefined;
    }

    function forgetCookies() {
      els.s2.value = "";
      els.swid.value = "";
    }

    function renderProvider() {
      const espn = els.provider.value === "espn";
      els.private.hidden = !espn;
      els.userRow.hidden = espn;
      els.leagues.hidden = espn;
    }

    // The source to read, or null (with the problem shown and focused) if the form is incomplete.
    function sourceFrom(provider, leagueId, extra = {}) {
      if (!ID_PATTERNS[provider].test(leagueId)) {
        status(`Enter your ${PROVIDERS[provider]} league ID: the number from your league's address.`, true);
        els.league.focus();
        return null;
      }
      const source = { provider, league_id: leagueId, ...extra };
      if (provider === "espn") {
        const keys = cookies();
        if (keys === undefined) {
          status("Add both espn_s2 and SWID for a private league, or leave both empty.", true);
          els.private.open = true;
          (els.s2.value.trim() ? els.swid : els.s2).focus();
          return null;
        }
        Object.assign(source, keys);
      }
      return source;
    }

    function failed(error) {
      status(error.message, true);
      if (error.code === "espn_private_league") {
        els.provider.value = "espn"; // "Sync again" may have read ESPN with Sleeper picked here
        renderProvider();
        els.private.open = true;
        els.s2.focus();
      }
    }

    // Hiding the element that has focus drops it to the page: move it somewhere useful first.
    function keepFocus(container, fallback) {
      if (container.contains(document.activeElement)) fallback.focus();
    }

    // ---------- Finding the league and your team ----------

    async function find() {
      if (busy || !hooks.loaded()) return;
      const extra = els.provider.value === "espn" && season() ? { season: season() } : {};
      const source = sourceFrom(els.provider.value, els.league.value.trim(), extra);
      if (!source) return;
      setBusy(true);
      status(`Reading the league from ${PROVIDERS[source.provider]}…`);
      try {
        preview = await Store.imports.preview(source);
      } catch (error) {
        preview = null;
        keepFocus(els.choose, els.league);
        els.choose.hidden = true;
        failed(error);
        return;
      } finally {
        setBusy(false);
      }
      renderChoices();
      status(preview.teams.length
        ? `Found ${preview.name}, ${preview.teams.length} teams. Pick yours.`
        : `${preview.name} has no teams yet.`, !preview.teams.length);
      if (preview.teams.length) els.team.focus();
    }

    function renderChoices() {
      els.choose.hidden = !preview || !preview.teams.length;
      if (els.choose.hidden) return;
      els.teamLabel.textContent = `Your team in ${preview.name}`;
      els.team.replaceChildren(...preview.teams.map((team) => {
        const owner = team.owner && team.owner !== team.name ? ` (${team.owner})` : "";
        const option = el("option", null, `${team.name}${owner}, ${team.players} players`);
        option.value = team.id;
        return option;
      }));
      // Importing the same league again: start on the team imported last time.
      const last = current?.imported;
      if (last && last.provider === preview.provider && last.league_id === preview.league_id
        && preview.teams.some((team) => team.id === last.team_id)) {
        els.team.value = last.team_id;
      }
    }

    async function lookup() {
      const username = els.username.value.trim();
      if (!USERNAME.test(username)) {
        status("Enter your Sleeper username: letters, numbers, and underscores.", true);
        els.username.focus();
        return;
      }
      setBusy(true);
      status("Looking up your Sleeper leagues…");
      let result;
      try {
        result = await Store.imports.sleeperLeagues(username, season());
      } catch (error) {
        els.leagues.replaceChildren();
        failed(error);
        return;
      } finally {
        setBusy(false);
      }
      if (!result.leagues.length) {
        els.leagues.replaceChildren();
        status(`${username} has no Sleeper leagues for ${result.season}.`, true);
        return;
      }
      const list = el("ul", "import-league-list");
      for (const league of result.leagues) {
        const button = el("button", "btn btn-quiet btn-small", league.teams ? `${league.name}, ${league.teams} teams` : league.name);
        button.type = "button";
        button.dataset.league = league.league_id;
        button.disabled = busy;
        button.addEventListener("click", () => {
          if (busy) return;
          els.league.value = league.league_id;
          find();
        });
        const item = el("li");
        item.append(button);
        list.append(item);
      }
      els.leagues.replaceChildren(list);
      status(`${result.leagues.length === 1 ? "1 league" : `${result.leagues.length} leagues`} for ${username}. Pick one.`);
      list.querySelector("button").focus();
    }

    // ---------- Importing ----------

    async function importTeam(source, verb) {
      setBusy(true);
      status(`${verb} from ${PROVIDERS[source.provider]}…`);
      let importing = false;
      let done = false;
      try {
        const id = await hooks.ensureLeague();
        hooks.setImporting(true);
        importing = true;
        const result = await Store.imports.run(id, source, { key: hooks.profile() });
        forgetCookies();
        const players = result.league.roster.length;
        const missed = result.unmatched.length;
        const message = `${verb === "Syncing" ? "Synced" : "Imported"} ${result.league.imported.team_name}: `
          + `${players === 1 ? "1 player" : `${players} players`}`
          + (missed ? `, ${missed} left off (listed below).` : ".");
        preview = null;
        hooks.setImporting(false);
        importing = false;
        hooks.onImported(result);
        els.choose.hidden = true;
        els.leagues.replaceChildren();
        status(message);
        done = true;
      } catch (error) {
        if (error.conflict) {
          await hooks.onConflict(error.league);
          status("This league was changed in another tab or on another device, so it wasn't imported. "
            + "Showing the latest version: import again to replace it.", true);
          return;
        }
        failed(error);
      } finally {
        if (importing) hooks.setImporting(false);
        setBusy(false);
      }
      // "Sync again" is showing (and enabled) now; the button that had focus is hidden.
      if (done) els.sync.focus();
    }

    function runImport() {
      if (!preview || busy) return;
      if (!els.team.value) {
        status("Pick your team.", true);
        els.team.focus();
        return;
      }
      const extra = { team_id: els.team.value };
      if (preview.provider === "espn") extra.season = preview.season;
      const source = sourceFrom(preview.provider, preview.league_id, extra);
      if (source) importTeam(source, "Importing");
    }

    function sync() {
      const last = current?.imported;
      if (!last) return;
      if (busy) return;
      const extra = { team_id: last.team_id };
      // ESPN keeps a league's id from season to season: a season typed in moves it to that one.
      if (last.provider === "espn") extra.season = season() || last.season;
      const source = sourceFrom(last.provider, last.league_id, extra);
      if (source) importTeam(source, "Syncing");
    }

    // ---------- Showing a league ----------

    function synced(iso) {
      const when = new Date(iso);
      return Number.isNaN(when.getTime()) ? iso : when.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    }

    function render(league) {
      // A league found before the profile had any is kept when the first one is made for it.
      const changed = league?.id !== current?.id && !(current === null && preview);
      current = league;
      const last = league?.imported;
      els.synced.hidden = !last;
      if (last) {
        els.source.textContent = `Imported from ${PROVIDERS[last.provider]}: ${last.league_name}, as ${last.team_name}. `
          + `Last synced ${synced(last.synced)}.`;
      }
      const unmatched = last?.unmatched || [];
      els.unmatched.hidden = !unmatched.length;
      els.unmatchedSummary.textContent = unmatched.length === 1
        ? "1 player was left off" : `${unmatched.length} players were left off`;
      els.unmatchedList.replaceChildren(...unmatched.map((p) => {
        const name = p.name || `${PROVIDERS[last.provider]} player ${p.provider_id}`;
        const meta = [p.position, p.team].filter(Boolean).join(", ");
        const why = p.reason === "roster_full" ? ", past the 40-player limit" : "";
        return el("li", null, meta || why ? `${name} (${[meta, why.slice(2)].filter(Boolean).join("; ")})` : name);
      }));
      if (changed) {
        // Another league: start its form from where it was imported, if it was.
        preview = null;
        els.choose.hidden = true;
        els.leagues.replaceChildren();
        forgetCookies(); // they belong to the last league's import
        if (last) {
          els.provider.value = last.provider;
          els.league.value = last.league_id;
        }
        renderProvider();
        status("");
      }
      setBusy(busy);
    }

    els.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!busy && hooks.loaded()) find();
    });
    els.provider.addEventListener("change", () => {
      preview = null;
      els.choose.hidden = true;
      renderProvider();
    });
    els.lookup.addEventListener("click", lookup);
    els.username.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        if (!busy) lookup();
      }
    });
    els.run.addEventListener("click", runImport);
    els.sync.addEventListener("click", sync);
    renderProvider();
    setBusy(false);
    return { render, refresh: () => setBusy(busy) };
  }

  return { mount };
})();
