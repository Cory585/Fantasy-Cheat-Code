# Fantasy Cheat Code

Fantasy football tools built on free public data from Sleeper, ESPN, and nflverse.

| Tool | Page | What it does |
|---|---|---|
| Trade analyzer | `/` | Values each side of a trade over replacement, adjusted for schedule, recent form, and injuries; explains why each side wins or loses and breaks down every player's strengths and concerns |
| Player finder | `/finder/` | Finds players by tag: slot or outside receiver, deep threat, high target share, red-zone target, workhorse or goal-line back, hot streak, rookie, and more. Searches can be saved on your profile, with how many players are new since |
| Flagged players | `/flagged/` | Keeps a list of waiver targets (flag them here, in the finder, or on a player's page) with a private note on each, narrowed by the finder's tags or a name/note filter and sorted by how many chosen tags each fits |
| Injury report | `/injuries/` | This week's injury report with players new to it first, by team, position, week, your lineup, or your flagged players |
| Waiver wire | `/waivers/` | The best players on none of your rosters, ranked by value over replacement plus openings and rising roles, in tiers, with who to drop; an imported league leaves out every team's players and shows the odds each claim goes through |
| Start/sit | `/start-sit/` | Picks who to start in a week with a confidence level and reasons, or sets the best lineup for any of your leagues; shows each game's weather, dome, and Vegas total, and the week's shootouts and worst weather |
| Draft masterclass | `/draft/` | Lays out your snake-draft picks and who's likely available at each, warns when a position's best tier is about to run dry, and follows an ESPN draft live as picks are made |
| Defense breakdown | `/defense/` | The best defenses to start this week, then ranks each defense's line, linebackers, corners, and safeties against the league, with unit results, fantasy points allowed by position, and upcoming DST projections |
| This week | `/week/` | A checklist for each league: starters who might not play, empty spots, what changed since your last visit, the closest calls, and flagged players on the injury report; prints cleanly |
| My team | `/team/` | Saves your roster, lineup spots, and fantasy playoff weeks for each league, or imports them from a Sleeper or ESPN league |
| Profile | `/profile/` | Holds your leagues (up to 10): add, rename, remove, and move them to another device |
| Player profiles | `/player/?id=…` | Bio, NFL and college stats, combine results, and this season's usage by week (snap, target, and carry share, red-zone touches, points) |
| Compare players | `/compare/?p=…&p=…` | Two to four players side by side: projection, points per game, red-zone touches, schedule, tags, and weekly usage charts, with the best in each row marked |
| Tier lists | `/tiers/` | Groups each position (or flex) into tiers where projected points drop sharply, for this week or the rest of the season, with each player's fantasy playoff matchups |

Across the site:

- **Light and dark mode.** A round switch on every page (moon for dark, sun for light): fixed to the bottom-right corner on wide screens, and at the top right beside the site name on narrower ones, so it never covers content. It follows the system setting until you use it, then remembers your choice.
- **Star portrait.** The main pages show a star player's headshot dissolving in and out of the backdrop in dithered dots, tinted to the player's jersey. The same star carries over as you switch pages, and only the first page of a visit fades it in. A new star appears about once a minute.
- **Rank colors.** On the Defenses page, each stat bar is shaded by league rank, from blue at the top through yellow to vermillion at the bottom.
- **Share images.** The trade verdict, a start/sit call, and your lineup each have a Share image button that draws a card (players, verdict, top reasons) to copy into a league chat or download, plus a link that reopens the same result. Cards are drawn in the browser; nothing is uploaded.
- **Installable and offline.** The site can be installed as an app (home-screen icon, opens without the browser bar). A service worker serves saved pages and public data when the network is down, with a banner saying when they were saved; your leagues and flags are never stored by it.
- **Data freshness.** Under each page's title, a Data list says when projections were synced and when the injury report, forecasts, and other data were last collected, and calls out anything out of date. Opening a page on old data starts an update, and the page offers a reload when it's done.
- **Color-blind-safe palette.** Good and bad are blue and vermillion rather than green and red, positions use the Okabe-Ito colors, and every colored mark also says what it means in text, so nothing depends on telling red from green.

## Releases

**v1.0.0 is the first release.** Releases are tagged on `main` as `vMAJOR.MINOR.PATCH` and
listed on the repository's Releases page with their notes:

- **Patch** (`v1.0.1`): bug fixes only.
- **Minor** (`v1.1.0`): new features or pages that keep existing links, saved leagues, and the API working.
- **Major** (`v2.0.0`): changes that break them.

## Architecture

```mermaid
flowchart LR
    subgraph sources["External data (public, no auth)"]
        sleeper["Sleeper<br/>players, projections"]
        espn["ESPN<br/>projections, byes, ADP, teams"]
        nflverse["nflverse<br/>stats, schedules, injuries, snaps,<br/>play-by-play, combine"]
        meteo["Open-Meteo<br/>game-time forecasts"]
        espnAth["ESPN athlete API<br/>bios, career stats"]
    end

    subgraph jobs["Offline jobs (run by hand or on a schedule)"]
        sync["python -m app.data.sync"]
        collect["python -m app.data.collect"]
        train["python -m app.defense.train<br/>python -m app.kicker.train"]
    end

    subgraph store["Local data (backend/data/, gitignored)"]
        cache[("players.json<br/>player pool + projections")]
        db[("fantasy.db<br/>SQLite stats, market, weather")]
        models[("defense_model.json<br/>kicker_model.json")]
        profiles[("profiles.db<br/>ESPN profile cache")]
        leaguesdb[("leagues.db<br/>leagues, flags, and saved searches per profile")]
    end

    subgraph api["FastAPI app (backend/app)"]
        mw["Middleware<br/>rate limit, body size, security headers"]
        routes["Routes<br/>/players /trades /start-sit /draft<br/>/defenses /leagues /flags /searches<br/>/tags /injuries /meta"]
        deps["dependencies.py<br/>reloads data when files change"]
        services["Services<br/>valuation, trade analyzer, start/sit,<br/>K/DST models, defense breakdown,<br/>draft planner, outlooks, profiles"]
    end

    subgraph web["Browser (frontend/, static)"]
        pages["Pages<br/>trade, start/sit, draft, defense,<br/>injuries, finder, flagged,<br/>team, profile, player"]
        ls[("localStorage<br/>profile key, theme")]
    end

    sleeper --> sync
    espn --> sync
    espn --> collect
    nflverse --> collect
    meteo --> collect
    sync --> cache
    collect --> db
    db --> train
    train --> models

    cache --> deps
    db --> deps
    models --> deps
    deps --> services
    routes --> services
    mw --> routes
    services -- "on demand, rate-limited" --> espnAth
    services <--> profiles
    routes <--> leaguesdb

    pages -- "fetch JSON" --> mw
    pages <--> ls
```

The sync and collect jobs are the only things that call Sleeper, ESPN, nflverse, or Open-Meteo in
bulk. The train jobs fit the kicker and DST matchup models from the collected history. API
requests read the local files, which reload when they change, so a fresh sync shows up without
a restart. The one exception is player profiles: they're fetched from ESPN on demand, cached,
and rate limited in both directions. All outbound requests go through one rate-limited client
(`app/data/sources/http.py`). The same FastAPI process serves the static frontend.

```
backend/
  app/
    main.py        app, middleware, router registration, static site
    config.py      settings from environment variables
    api/           routes, dependency wiring, errors, rate limiting, security headers;
                   profile_key.py is what every profile route (/leagues, /flags, /searches) shares
    services/      valuation, trades, start/sit, draft, defense breakdown, matchups, outlooks, profiles
    data/          sync and collect jobs, repositories, caches, sources/ (Sleeper, ESPN, nflverse, weather)
    defense/       DST features, scoring, ridge model, and training
    kicker/        kicker features and training (shares the DST model code)
    models/        Pydantic request and response models
  tests/           unit, API, property, stress, fuzz, and e2e/ browser tests
frontend/          static HTML, CSS, and JS, one folder per page, plus shared scripts:
                   player-search.js (helpers every page uses), league-store.js (the profile API
                   client), flags.js and saved-searches.js (UI shared across pages)
```

## Getting started

From `backend/`:

```
python -m venv .venv
.venv/Scripts/activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python -m app.data.sync         # player pool and projections (about 15 seconds)
python -m app.data.collect      # stats, schedules, injuries, ADP (about 10 seconds, optional)

# Optional: history for the defense breakdown and the kicker/DST matchup models used by
# start/sit. The models train on every collected season after the first; more seasons
# give them more history (2018-2026 takes a few minutes).
python -m app.data.collect --seasons 2018-2026
python -m app.defense.train
python -m app.kicker.train

uvicorn app.main:app --reload

```

While it runs, the API keeps its data fresh: it syncs and collects again every 6 hours
(`AUTO_REFRESH_HOURS`), and when a page is opened on data more than 3 hours old
(`REFRESH_ON_OPEN_HOURS`). Set `AUTO_REFRESH_HOURS=0` (PowerShell: `$env:AUTO_REFRESH_HOURS = "0"`)
to turn that off and run `python -m app.data.refresh` yourself.

Open http://localhost:8000 for the site and http://localhost:8000/docs for the interactive API
docs. Without a sync the API uses fictional sample players; without a collect, values use
provider projections only (no schedule, form, or ADP), and the defense breakdown page
says its stats aren't available yet.

## API

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness check |
| `GET /meta` | Data source (`synced` or `sample`), season, synced weeks, scoring, current week, whether the sync is from an earlier week (`synced_week`, `stale`), how fresh each collected dataset is (`data`), and whether a refresh is running (`refreshing`) |
| `GET /players?position=RB`, `GET /players/{id}` | Player pool |
| `GET /players/{id}/profile` | Bio, career and college stats, combine |
| `GET /players/{id}/usage` | This season's usage by week, with missed games and byes marked |
| `GET /players/compare?ids=…&ids=…` | Two to four players side by side |
| `GET /tags`, `GET /tags?player={id}` | Player tags (slot receiver, workhorse back, hot streak, ...) with what earns each and who has them |
| `GET /injuries?week=10` | The week's injury report for fantasy players (latest by default), new injuries first |
| `GET /waivers?horizon=ros&league=<id>` | Waiver pickups for a profile (`X-Profile-Key`), with tiers, reasons, claim odds (imported leagues), and a drop from the league |
| `POST /trades/analyze` | Trade values for both sides (FLEX and SUPERFLEX spots count) |
| `GET /start-sit?player=7564&player=6794&week=11` | Who to start, with confidence and reasons |
| `GET /start-sit/environment?week=11` | The week's games by Vegas total and by weather (wind, rain, snow) |
| `POST /start-sit/lineup` | Best lineup from a roster for a week |
| `GET /tiers?position=RB&horizon=week` | Players at a position (or FLEX) grouped into tiers (`&playoff_weeks=15-17` adds playoff schedules) |
| `GET /draft/plan?teams=12&slot=5&rounds=15` | Your picks and likely targets at each |
| `POST /draft/live`, `GET /draft/live/{session}/events` | Follow an ESPN league's draft live (Server-Sent Events) |
| `GET /defenses?season=2026` | Every defense with position-group ranks, points allowed, and DST points per game |
| `GET /defenses/week?week=11` | Every defense ranked for a week by start/sit expected points, with reasons; finals and byes listed apart |
| `GET /defenses/{team}` | One defense by position group and unit, with league ranks, fantasy points allowed, and next games' DST projections |
| `GET /leagues`, `POST /leagues` | The leagues on a profile (`X-Profile-Key` header), and adding one |
| `GET /leagues/{id}`, `PUT /leagues/{id}`, `DELETE /leagues/{id}` | One league: read, save (send `If-Match` with its `version` to refuse overwriting a newer save: `409 league_conflict`), remove |
| `POST /leagues/import/sleeper-leagues`, `POST /leagues/import/preview`, `POST /leagues/{id}/import` | Find a Sleeper user's leagues, read a Sleeper or ESPN league's teams, and import yours into a league on the profile (or sync it again), listing any players left off |
| `GET /leagues/{id}/mates` | Every team's roster in an imported league, read-only |
| `GET /flags`, `PUT /flags/{player_id}`, `DELETE /flags/{player_id}` | Flagged players (waiver targets) on a profile (`X-Profile-Key` header): list, flag (optionally with a private `note`), unflag; up to 100 |
| `GET /searches`, `POST /searches`, `PUT /searches/{id}`, `DELETE /searches/{id}` | Saved Player finder searches on a profile (`X-Profile-Key` header): list, save, rename or refresh, remove; up to 20 |

Example trade:

```json
{
  "side_a": {"player_ids": ["te2"]},
  "side_b": {"player_ids": ["rb1"]},
  "league": {"num_teams": 12, "roster_slots": {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "SUPERFLEX": 1}}
}
```

`league.scoring` is optional: projections are synced for one scoring format, so a different
one is refused (`422 scoring_unavailable`) rather than silently valued in the synced format.

Errors are always `{"detail": "...", "code": "..."}`.

## Testing

```
pip install -r requirements-dev.txt
pytest                  # everything, about a minute
pytest -m "not e2e"     # skip the browser tests
pytest -m realdata      # check the data and DST model against real NFL history (needs 2018-2026 collected)
ruff check .            # lint (errors and security rules, see ruff.toml)
```

No test contacts an outside provider.

## Safety checks (CI)

Every pull request and push to `main` runs five checks in GitHub Actions
(`.github/workflows/ci.yml`):

| Check | What it stops |
|---|---|
| Guard (`scripts/guard.py`) | Secrets (private keys, API tokens, hardcoded passwords), `.env`/key/database files, `backend/data/`, files over 1 MB, merge-conflict markers, leftover debuggers, and AI attribution in commit messages |
| Secret scan (gitleaks) | Secrets anywhere in the pushed commits, with gitleaks' full rule set |
| Lint (ruff, `node --check`) | Python errors (undefined names, unused imports), security issues (bandit rules), and JavaScript that doesn't parse |
| Tests | The full suite, browser tests included |
| Dependency audit (pip-audit) | Dependencies with known vulnerabilities |

Dependabot opens weekly PRs for outdated pip packages and Actions.

The same guard runs locally before you commit and push. Turn the hooks on once per clone:

```
git config core.hooksPath .githooks
```

`pre-commit` checks what's staged; `pre-push` checks every commit being pushed and runs ruff.
A line that trips the guard on purpose can end with `guard: allow`. `--no-verify` skips the
hooks, but CI still runs.

To make the checks binding, protect `main` on GitHub (Settings > Branches): require a pull
request and require the five CI checks to pass before merging.

## More detail

[`backend/README.md`](backend/README.md) covers data sources and the database schema, how trade
values and start/sit calls are calculated, the draft guide, error codes, rate limits, security
headers, profile caching, the kicker and DST models with their backtests, the defense
breakdown, and the test suite.

## Next steps

- Lineup impact in the trade analyzer: the optimal starting lineup before and after the trade, using `roster_ids`.
- Draft guide that accounts for your roster so far.
