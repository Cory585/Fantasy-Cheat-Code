# Backend

## Player data

The API reads players from a local cache (`backend/data/players.json`, gitignored).
Build or refresh it with the sync job, from `backend/`:

```
python -m app.data.sync                         # current week -> week 18, PPR
python -m app.data.sync --scoring half_ppr      # standard | half_ppr | ppr
python -m app.data.sync --start-week 10 --end-week 18
python -m app.data.sync --no-espn               # Sleeper projections only
python -m app.data.sync --force                 # write even if far fewer players than the current cache
```

The sync never replaces the cache with an empty one. It stops with an error when the start
week is past the end week (for example, when Sleeper's current week is a playoff week). It also
won't write a cache with under half the current cache's players unless you pass `--force`.
Provider records that don't parse are logged and skipped.

### Keeping it fresh

Projections and the injury report change daily, and the pages warn when the sync is from an
earlier week. While the API runs it keeps them fresh by itself:

| Setting | Default | What it does |
|---|---|---|
| `AUTO_REFRESH_HOURS` | 6 | Runs both jobs this often, starting right away if nothing has refreshed the data for that long. `0` turns all automatic refreshing off |
| `REFRESH_ON_OPEN_HOURS` | 3 | Opening a page when the data is older than this runs them early. `0` turns this off. Every visitor shares it, so it's also the fastest visits can make the server read the providers (Sleeper asks for few pulls of its player list) |

To refresh once by hand, or from cron with `AUTO_REFRESH_HOURS=0`, run
`python -m app.data.refresh`.

Pages open on the data the server has and don't wait for a refresh. `/meta` answers
`"refreshing": true` while one runs; the page says it's getting the latest data and offers a
Reload button once there's something new.

The jobs run on a background thread, on the clock's time, so one that came due while the
computer slept runs within a minute of waking. Each run syncs in the scoring format the
cache already has, collects the datasets that change during the week (the heavy ones, like
play-by-play, at most daily), and records itself in `data/refresh_state.json`, so restarts don't
refresh again at once; when the sync couldn't reach a provider it's tried again after half an hour.
`data/refresh.lock` keeps several workers or a cron run from refreshing at the same time (one left
by a server stopped mid-refresh is taken over after 3 minutes). A failed run is logged and the current files keep serving; the API reloads the
files once a run replaces them.

The running API picks up a new cache without a restart. If no cache exists (or it can't be
read), the API falls back to the fictional sample players in `app/data/sample_players.py`, and
`/meta` reports `"source": "sample"`.

### Sources

| Source | Used for | Notes |
|---|---|---|
| Sleeper `/v1/players/nfl` | Player pool, teams, injury status | Free, no auth. Sleeper asks for at most one pull per day. |
| Sleeper `/projections/nfl/{season}/{week}` | Weekly projections | Undocumented endpoint; may change. |
| ESPN `leaguedefaults/{1,3}?view=kona_player_info` | Weekly projections | Undocumented, no auth. `1` = standard, `3` = PPR; half-PPR is derived from PPR minus 0.5 x receptions. |
| ESPN `seasons/{season}?view=proTeamSchedules_wl` | Team abbreviations, bye weeks | |

Each player's `ros_projection` is the mean of the sources that project them
(`projection_sources` shows each one). The API recomputes both from `weekly_projections` for
the current week on (skipping the current week once the player's team has played), so played
weeks stop counting as the season goes on, without a re-sync.

**The current week** (`app/services/season.py`) is shared by start/sit, tiers, tags, defenses,
and rest-of-season projections. With a collected schedule it's the first week with a game
still to play; without one it's the calendar week (weeks turn over on Tuesdays, counted from
Sleeper's season start date saved by the sync, or the Tuesday after Labor Day), kept within
the synced weeks. `/meta` reports it as `current_week`, along with `synced_week` (the week the
sync ran) and `stale` (true when that's before the current week: rest-of-season totals still
drop played weeks, but projections, injuries, and the player pool are from that week). Players are joined by Sleeper's `espn_id`
where present, otherwise by normalized name + position (+ team). D/ST is joined by team.

### Rate limiting

Every outbound request goes through `app/data/sources/http.py`:

- Requests to the same host are spaced at least `REQUEST_INTERVAL_SECONDS` apart (default `1.0`).
- 429 and 5xx responses are retried with exponential backoff, honoring `Retry-After`.

A full sync is about 13 requests and takes ~15 seconds. API requests never call
Sleeper or ESPN directly; they only read the cache.

### Settings (environment variables)

| Variable | Default |
|---|---|
| `PLAYER_CACHE_PATH` | `backend/data/players.json` |
| `DATABASE_PATH` | `backend/data/fantasy.db` |
| `REQUEST_INTERVAL_SECONDS` | `1.0` |
| `DST_MODEL_PATH` | `backend/data/defense_model.json` |
| `KICKER_MODEL_PATH` | `backend/data/kicker_model.json` |
| `MODEL_WEIGHT` | `0.5` (share of a K/DST weekly projection from its matchup model) |
| `MAX_STORED_FLAGS` | `1000000` (flagged players kept across every profile) |
| `MAX_STORED_SEARCHES` | `200000` (saved Player finder searches kept across every profile) |

## Player and team database

`python -m app.data.collect` gathers stats, schedules, injuries, and market data into a
SQLite database at `backend/data/fantasy.db` (gitignored, about 50 MB for one season plus
the full schedule history). A full run is 9 requests and takes about 10 seconds.

```
python -m app.data.collect                                   # everything, current season
python -m app.data.collect --seasons 2022-2026               # history (used to train the K and DST models)
python -m app.data.collect --datasets player_week_stats,injuries
```

Re-running replaces rows with the same key, so it's safe to run daily. `espn_market` keeps
one snapshot per day, so trends in rostered % and ADP build up over time.

A running API reloads once a collection finishes (each run is marked in `collection_runs`), not
on every write while it's in progress, and keeps serving the previous data while it rebuilds.

| Table | Source | What's in it |
|---|---|---|
| `teams` | ESPN sports API | Names, colors, logos |
| `players` | nflverse | Every player, with GSIS, ESPN, PFR, and PFF IDs, bio, and draft info |
| `games` | nflverse | Schedule and results since 1999, with Vegas spread and total, roof, weather |
| `player_week_stats` | nflverse | ~150 stats per player per week (passing, rushing, receiving, kicking, defense, target share, fantasy points) |
| `team_week_stats` | nflverse | Team offense, defense, and special teams per week |
| `snap_counts` | nflverse | Offense, defense, and special teams snaps and share |
| `injuries` | nflverse | Weekly injury report status and practice participation |
| `espn_player_market` | ESPN Fantasy | Rostered %, started %, ADP, auction value, standard and PPR draft rank |
| `team_game_offense` | nflverse play-by-play | Per offense per game: neutral pass rate over expected (coaching tendency), plays, dropbacks, sacks taken, turnovers, EPA per dropback |
| `player_game_usage` | nflverse play-by-play | Per player per game: targets by field location (left/middle/right), air yards, deep (20+), behind-the-line, red-zone, end-zone, and third-down targets; red-zone and goal-line carries |
| `game_weather` | ESPN venues + [Open-Meteo](https://open-meteo.com) | Forecast temperature, wind, and precipitation for the 3 hours from kickoff, for unplayed games (Open-Meteo data is CC BY 4.0, free for non-commercial use) |
| `collection_runs` | | When each dataset was last collected, and when the last whole run finished |

### Linking players across sources

The `players` table maps IDs between providers. Trade-analyzer players carry an `espn_id`,
which joins to `players.espn_id`, then to stats and injuries by `gsis_id` and to snap
counts by `pfr_id`. About 94% of synced players link this way today.

Stats beyond the promoted columns live in a JSON `stats` column:

```sql
SELECT name, week, fantasy_points_ppr, json_extract(stats, '$.target_share') AS target_share
FROM player_week_stats
WHERE season = 2026 AND position = 'WR'
ORDER BY fantasy_points_ppr DESC
LIMIT 10;
```

### Other ESPN data available (not collected yet)

ESPN's public sports API (`site.api.espn.com`, no auth) also serves team rosters with
depth info, per-player game logs, news, scoreboards, and standings. These are easy to add
as new datasets. Private ESPN league data (your league's rosters and settings) needs the
`espn_s2` and `SWID` cookies from a logged-in browser.

All sources here are public APIs or published data files. No scraping is needed.

## How trade values are calculated

1. **Projection.** Each player's rest-of-season projection starts as the mean of Sleeper's and
   ESPN's weekly projections over the remaining weeks, from the current week through week 18
   (games already played are skipped). Projections are for the scoring format the data was
   synced with; a trade request for another format is refused (`422 scoring_unavailable`).
2. **Schedule-adjusted recent form** (needs `app.data.collect`). Average points over the last
   4 games (within the last 6 weeks), times remaining games, times the player's strength of
   schedule. The final projection is 70% provider projection and 30% this estimate
   (`FORM_WEIGHT`). The form estimate is capped at ±25% of the provider projection, because it
   can't see role changes like a starter returning from injury. Players listed Out or on IR,
   and team defenses, use the provider projection only. So do players without weekly
   projections (a cache synced before they were stored): their total can't be cut to the
   remaining weeks, so it isn't a fair cap for the form estimate.
3. **Strength of schedule.** Each defense's fantasy points allowed per game to the position this
   season, relative to the league average and shrunk toward average for small samples, then
   averaged over the player's remaining opponents. Kickers use kicker points allowed (computed
   from field goals and extra points); defenses use opponents' points scored. Provider
   projections already account for opponents, so the schedule only adjusts the form estimate,
   so it isn't counted twice.
4. **Value over replacement.** Value is the projection minus the best player at the same
   position who wouldn't start in a league of this size, counting FLEX slots (the best RB, WR,
   or TE left after the position spots) and then SUPERFLEX slots (the best QB, RB, WR, or TE
   left, usually a QB, so superflex leagues value QBs more), then discounted for injury status
   (Q ×0.9, D ×0.75, O ×0.6, IR ×0.2).

Each valuation in the `/trades/analyze` response includes the projection used and an `outlook`
with remaining opponents, schedule rank (1 = easiest at the position), and recent points per game.

### Why a side wins or loses, and each player's strengths

Every player in the response also gets a breakdown (`app/services/valuation.py`):
`position_rank` by projection, a `tier` for the league size (RB1 = top 12 RBs in a 12-team
league), whether they'd `starter` given the lineup slots, and plain-language `strengths` and
`concerns`: top-3 or starting status, points over replacement, remaining schedule, recent form
(adjusted for the schedule) against projections, the injury discount, whether Sleeper and ESPN
agree (within 5%) or disagree (15% or more), and that kickers and defenses are streamable.

Each side gets `reasons` (`app/services/trade_reasons.py`), most important first and marked
`plus`, `minus`, or `neutral`:

| Reason | Example |
|---|---|
| `value` | Receives 132 points of value for 108 sent (+24) |
| `best_player` | Gets the best player in the deal: Jahmyr Gibbs (RB1, 108 value) (3+ players in the trade) |
| `roster_spots` | Consolidates 2 players into 1, opening 1 roster spot for a waiver pickup |
| `starters` | Gets 1 starter back for 2 sent, in a league with these lineup slots |
| `positions` | Stronger at RB: +22 points of value / Thinner at WR: −46 points of value |
| `schedule` | Players coming in have easier remaining schedules (6% more points allowed by their opponents) |
| `form` | Gets a player whose recent form points above projections |
| `injury` | Takes on injury risk / Moves injury risk |
| `uncertainty` | Sleeper and ESPN disagree on a player coming in |

The trade page shows these as a "Why Team A wins / Team B loses" panel under the verdict and a
card per player below the value bars.

## Draft guide

`GET /draft/plan` (and the page at `/draft/`) lays out a snake draft for your league size,
draft slot, and number of rounds:

| Parameter | Default | Range |
|---|---|---|
| `teams` | 12 | 4 to 20 |
| `slot` | required | 1 to `teams` (your draft position; 1 = first pick) |
| `rounds` | 15 | 1 to 25 |
| `targets` | 5 | 1 to 20 players per pick |

Your pick in round *r* is `slot` in odd rounds and `teams + 1 - slot` in even rounds.

Players are ranked into one board: first by ESPN average draft position (the latest
`espn_player_market` snapshot, joined on `espn_id`), then players with no ADP by projection.
At each pick, every player ranked ahead of it is assumed to be gone, and the next `targets`
players are suggested. Without a collected database, the whole board is ranked by projection
(`adp_source` in the response says which).

The response also includes what the page's diagrams use:

- `board`: a mock draft for every pick in the draft (`teams x rounds`), assuming each team takes
  the top-ranked player left. The page colors it by position, so position runs stand out.
- `picks[].picks_until_next`: how many picks other teams make before your next one (0 at the turn,
  `null` after your last pick). The page draws these as arcs on the pick timeline.
- `picks[].position_mix`: the positions of the players other teams likely take before your next
  pick, assuming you take the top-ranked player. The page shows it as a stacked bar on each pick.
- `tier` on every target and board entry: the player's tier at their position, from the same
  tiering as `/tiers` (by projection, for a league of `teams`). Tiers come from the full pool,
  so they don't shift as players are drafted. `null` past the tiered depth.
- `picks[].tier_alerts`: positions whose best tier left at this pick is likely gone, or down to
  one player, by your next pick. Each has the `tier`, how many of its players are `left` at
  this pick, and how many are likely still there at your next (`left_at_next`), from the same
  ADP board as `position_mix`. Sorted most urgent first; none after your last pick. The page
  shows up to three per pick ("Last chance: all 3 Tier 1 RBs left are likely gone before 2.08").

It doesn't yet account for your roster so far.

For a draft in progress, pass the players already taken as repeated `drafted` ids, and
`picks_made` (picks in so far, which can be more than the drafted ids found, since a league can
draft someone outside the player pool). Drafted players come off the board, your past picks are
left out of `picks`, and `board` covers only the picks still to come (index 0 is pick
`picks_made + 1`).

### Live ESPN drafts

The draft page can follow an ESPN league's draft as it happens (`app/api/live_draft.py`):

| Endpoint | What it does |
|---|---|
| `POST /draft/live` | Body `{"league_id": "123456"}`, plus `espn_s2` and `swid` for a private league, and optionally `season` (default: this year from August, last year before then; `LIVE_DRAFT_SEASON_MONTH` moves the cutover). Reads the draft once, so a wrong id or cookie fails right away, then returns a `session_id` and the draft. |
| `GET /draft/live/{session_id}` | The draft now: status (`pre_draft`, `in_progress`, `complete`), teams in draft order, rounds, and every pick so far matched to the player pool by ESPN id. |
| `GET /draft/live/{session_id}/events` | Server-Sent Events: a `draft` event with the same JSON now and whenever the draft changes (a pick, a corrected pick, the draft order, a team name), until the draft is complete. `problem` events (`{code, detail}`) report ESPN errors; the stream ends on `espn_private_league`, `espn_league_not_found`, or `live_draft_not_found`. |
| `DELETE /draft/live/{session_id}` | Ends the session and forgets the cookies. |

ESPN has no official API; this reads the league endpoint the ESPN draft room uses (views
`mDraftDetail`, `mSettings`, `mTeams`), so it can break if ESPN changes it. How it's kept safe
and light:

- **Cookies.** `espn_s2` and `SWID` are checked against strict patterns (so they can't inject
  headers), sent only to ESPN, held in memory only, and never logged or echoed back. They go
  when the session is deleted or unused for `LIVE_DRAFT_SESSION_HOURS` (default 6). The page
  clears them from its form once sent and keeps only the session id, in `sessionStorage`.
- **The session id** (32 random URL-safe characters) is the only key to a session, so treat it
  like a password for that draft.
- **Polling.** ESPN is read at most once per `LIVE_DRAFT_POLL_SECONDS` (default 4) per session,
  however many streams or tabs follow it. A stream runs for up to `LIVE_DRAFT_STREAM_HOURS`
  (default 1) before the browser reconnects, and stops as soon as its session ends.
- **Limits.** At most `LIVE_DRAFT_MAX_SESSIONS` (default 80) sessions at once, and connecting
  has its own rate limit bucket (below). All sessions share one ESPN rate,
  `LIVE_DRAFT_ESPN_REQUESTS_PER_SECOND` (default 20), so keep the session cap at or below that
  rate times the poll interval; a failed read is reused until the interval passes too. A session
  can have at most `LIVE_DRAFT_STREAMS_PER_SESSION` (default 6) event streams open and a client
  `LIVE_DRAFT_STREAMS_PER_CLIENT` (default 30); a stream over either cap gets a
  `live_draft_too_many_streams` problem and ends, and the browser tries again later.

The plan assumes a snake draft; for other ESPN draft types the picks still come through, and the
page says the plan may not match.

## Tier lists

`GET /tiers` (and the page at `/tiers/`) groups the players at a position into tiers: players
in the same tier are roughly interchangeable, and a new tier starts where projected points drop
sharply.

| Parameter | Default | Notes |
|---|---|---|
| `position` | required | `QB`, `RB`, `WR`, `TE`, `K`, `DST`, or `FLEX` (RB, WR, and TE ranked together) |
| `horizon` | `ros` | `ros` (rest of season) or `week` |
| `week` | current week | Only with `horizon=week`; must be within the synced weeks |
| `teams` | 12 | 4 to 20. Sets how deep the list goes, and flex replacement levels |
| `depth` | scaled to `teams` | 1 to 300 players. Default per team: QB 2.5, RB 5, WR 6, TE 2.5, K 1.5, DST 1.5, FLEX 10 |
| `playoff_weeks` | none | e.g. `15-17` (1 to 4 weeks within the regular season): adds each player's [playoff schedule](#fantasy-playoff-schedules) as `playoffs` |

Single positions are tiered by projected points (the schedule- and form-adjusted projection
for the rest of the season, or the week's consensus projection). FLEX is tiered by points over
replacement, so RBs, WRs, and TEs compare fairly; replacement levels come from filling every
lineup in a league of `teams` (the same as trade values). Players with no projection are left
out, so the week view is empty if the sync has no weekly projections for that week.

How breaks are placed (`app/services/tiers.py`): players are sorted by value and split into
contiguous tiers by optimal 1-D clustering, a dynamic program that minimizes the spread within
tiers (sum of squared distances to each tier's mean) plus a fixed cost per tier. That cost is
scaled to the average gap between neighboring players, so it works the same for season totals
and single weeks: a smooth run grows to a tier of about a sixth of the list (4 to 8 players)
before it splits, and one drop several times the average gap starts a tier on its own.

Each tier in the response has its `players` (with `rank`, `points`, and the tiered `value`),
its `high` and `low` values, and `drop_to_next`, the gap to the next tier's best player.

## Start/sit

`GET /start-sit` (and the page at `/start-sit/`) compares 2 to 8 players competing for one
lineup spot in one week and says who to start:

| Parameter | Default | Notes |
|---|---|---|
| `player` | required | Repeat once per player: `?player=7564&player=6794` |
| `week` | current week | Must be within the synced weeks. The current week is the first with games still to play, or the calendar week without a collected schedule (also in `/meta` as `current_week`). |
| `slot` | narrowest that fits | `QB`, `RB`, `WR`, `TE`, `FLEX` (RB/WR/TE), `SUPERFLEX` (QB/RB/WR/TE), `K`, `DST`. Every player must be eligible. |
| `starts` | 1 | How many of the players you can start (fewer than the number compared) |

How each player's week is scored (`app/services/start_sit.py`):

1. **Projection.** The mean of Sleeper's and ESPN's projections for that week. The sync job
   keeps these per week in `weekly_projections`; caches built before that, and sample data,
   use rest-of-season points per remaining game instead.
2. **Recent form against this opponent** (needs `app.data.collect`). Points per game over the
   last 4 games (within 6 weeks) times how much this opponent allows to the position, capped at
   ±25% of the projection and blended in at `FORM_WEIGHT`, as in trade values. Kickers and
   defenses use their [matchup models](#kicker-and-defense-models) instead when they're trained:
   the model's prediction, capped at ±50% of the projection, blended in at `MODEL_WEIGHT`.
3. **Injury risk.** Expected points are scaled by the chance of playing: Questionable 85%,
   Doubtful 30%, Out and IR 0%. Floor and ceiling describe the week if the player plays.
4. **Range.** Floor and ceiling are roughly the 10th and 90th percentile: the player's own
   week-to-week spread this season, shrunk toward a typical spread for the position when there
   are few games.
5. **Confidence.** The week is simulated 4,000 times (seeded, so results are repeatable).
   `recommendation.probability` is how often the last player in the lineup outscores the best
   one left out: 70% and up is `confident`, 58% and up is `lean`, anything closer is `toss_up`.
   Each player's `start_probability` is how often they were among the top `starts` scorers.

Each player also gets `reasons` (projection, matchup rank, Vegas implied team total, form,
matchup model, injury, bye), each marked `plus`, `minus`, or `neutral`. Byes are found from the
collected schedule (or the player's `bye_week` without one); games already final show the actual
score (for defenses, scored from the team's stat line).
Errors: `422 invalid_start_sit` (players can't share the spot, duplicates, too many starts),
`422 invalid_week`, `404 player_not_found`.

### Game environment: weather, domes, and Vegas totals

A game's `environment` has its Vegas over/under (`total`), its `badges`, and when the forecast
was made (`forecast_at`). It's under each player's `matchup` in `/start-sit` and
`/start-sit/lineup`, and on each week-view `/tiers` entry itself, next to `opponent` and
`home`. Forecasts come from `python -m app.data.collect --datasets weather` (`game_weather`,
Open-Meteo, averaged over the three hours from kickoff), matched to the schedule by ESPN's game
id; the roof and lines come from the schedule. Games already played show no forecast. The thresholds are in
`app/services/game_environment.py`:

| Badge | When | Why it matters |
|---|---|---|
| Wind *N* mph | wind of 15 mph or more | cuts passing and kicking |
| Rain *N*% | a 50%+ chance of precipitation above 32°F | wet balls: more fumbles, fewer deep passes |
| Snow *N*% | a 50%+ chance of precipitation at 32°F or below | slows passing and kicking |
| Dome | `roof` is `dome` or `closed`, or (with no roof known) ESPN says the venue is indoors; a roof left `open` is outdoors | weather doesn't matter (no other badge) |

Outdoor games without a forecast get no badges. `GET /start-sit/environment?week=11` lists the
week's games once each: `by_total` (highest over/under first) and `weather` (games with a wind,
rain, or snow badge, worst first: more badges, snow counting double, then the stronger wind),
each with the favorite and spread. Without a collected database both lists are empty.

### Kicker and defense models

Kicker and DST scoring depends on the game more than the player, so each has a matchup model:
a ridge regression on pre-game features (only what was known before kickoff), trained on
every collected season after the first (the first is only the prior). Train them after
collecting, and again whenever you want them to learn from new weeks:

```
python -m app.defense.train      # -> data/defense_model.json
python -m app.kicker.train       # -> data/kicker_model.json
```

Each feature is blended with last season's value early in the year. Every feature has an
expected direction (more wind hurts kickers, a QB who takes sacks helps defenses); when
correlated features push one the wrong way, it's dropped and the rest refit, so each
explanation in `reasons` points the sensible way. The API reloads the models when the files
change. Without them, kickers and defenses use the plain matchup factor above.

| Model | Features (`app/defense/features.py`, `app/kicker/features.py`) |
|---|---|
| DST | Opponent Vegas total (estimated when there's no line yet) and expected points-allowed score; point spread; opponent sack rate, pass-heavy play-calling, and pace; the expected opposing QB's sack and interception rates (with injuries); the defense's takeaways, QB hits, and passes defended; expected takeaways (both sides of the matchup combined); defenders out; wind |
| Kicker | Team Vegas total and point spread (both estimated the same way as for DST when there's no line yet; favorites kick more); FG accuracy (shrunk toward 85%) and PAT accuracy (toward 95%); share of 50+ yard attempts; kicker points the opponent allows; dome, wind, cold, altitude, home |

Each training run prints out-of-sample backtests: fit on earlier seasons, score on the next.
Mean absolute error per game (lower is better) and average weekly rank correlation (how well it
orders teams, higher is better), as of week 9 of 2026:

| Test season | DST model | DST, Vegas only | Kicker model | Kicker, before (PPG × matchup) | Kicker, Vegas only |
|---|---|---|---|---|---|
| 2020 | 4.08 / 0.32 | 4.03 / 0.32 | | | |
| 2021 | 4.36 / 0.26 | 4.36 / 0.27 | | | |
| 2022 | 3.87 / 0.21 | 3.88 / 0.20 | | | |
| 2023 | 4.27 / 0.28 | 4.28 / 0.27 | | | |
| 2024 | 3.99 / 0.35 | 4.07 / 0.33 | 3.77 / 0.23 | 4.08 / 0.11 | 3.82 / 0.20 |
| 2025 | 4.10 / 0.33 | 4.18 / 0.34 | 3.73 / 0.22 | 3.91 / 0.17 | 3.80 / 0.11 |
| 2026 (weeks 1-9) | 3.81 / 0.32 | 3.88 / 0.30 | 3.79 / 0.07 | 4.04 / 0.11 | 3.79 / 0.04 |

DST numbers are from 2018-2026 collected (`--seasons 2018-2026`), so the model trains on up to
seven seasons; the kicker columns are from 2022-2026. With only 2019 to learn from, the 2020
model (the no-fans season) was slightly worse than Vegas alone and ran about 0.6 points high;
from 2021 it matches or beats Vegas. `tests/realdata/test_real_model.py` holds it to that.

Both are mostly noise week to week (R² around 0.1 for DST and under 0.05 for kickers), so the
gains are modest. The newer DST features (QB-specific rates, pass rush, coverage, spread,
rest, and the matchup combinations) changed DST error by less than 0.02 points per game. The
kicker model cuts error by 4-7% against the points-per-game estimate start/sit used before.

The kicker model is deliberately small. Team scoring, pace, passing efficiency, attempts per
game, how often drives stall into field goals, the opponent's points and FG tries allowed,
and an expected-points estimate built from TD and FG drive rates were all tried. None added
anything out of sample once the Vegas line was in, so they were dropped. The spread matters
beyond the implied total: favorites kick more, because they take the points late and run out
the clock. Kicking has also changed: 50+ yard attempts went from 14% of tries in 2019 to 26%
in 2026, and league kicker scoring rose from about 7.4 to 8.5 points per game. So the kicker
model weights recent seasons more (a 2-season half-life), and with 4+ seasons its intercept
comes from the league trend rather than the lagging training average. That makes projections
unbiased (their mean matches the season's). Because kicker scores are right-skewed, it costs
about 0.01 in MAE for a lower RMSE.

The kicker job trains on every season in the database after the first. Collecting older
seasons (`python -m app.data.collect --seasons 2017-2026`) gives it more history to learn the
trend from: backtested on 2019-2026, the model then averages R² 0.029 (0.021 before these
changes), and it orders kickers better than the Vegas-only baseline in 7 of 8 seasons (its
MAE is lower in 5).

The DST model is small for the same reason. Opponent scoring, turnover rate, and passing
efficiency, QB passer rating and availability, receiver injuries, the defense's own sacks,
sack rate, points allowed, fantasy points per game, and pass EPA, expected sacks, rest, home,
and cold added nothing once the Vegas line was in: the sign constraint dropped most of them
every season. Dropping them lowered MAE and raised rank correlation slightly in every
backtest season. Recency weighting, separate models for sacks, takeaways, and points
allowed, and QB priors from the previous season were tried too, and didn't help.

Lines only exist about a week ahead, so later weeks used to fall back to the opponent's raw
points per game and a pick'em spread. Now they use an estimated line: a fit of Vegas implied
points on the team's scoring and the opponent's points allowed, made from the loaded games
that have lines. With lines removed from the backtest seasons, the stand-in line's error
falls from 2.4 to 1.8 points and the model's weekly rank correlation rises from 0.235 to
0.246. Reasons built on an estimate say "projected" instead of "Vegas".

Two data fixes came out of checking against real history. DST points count every sack from
play-by-play: nflverse's team stat lines only add up sacks credited to players, so they miss
team sacks (the 2022 Eagles' line had 69 of their official 70). And relocated franchises use
their current code in every table: schedules and injury reports had the 2018-2019 Raiders as
OAK while the stats said LV, which dropped them from those seasons.

`MODEL_WEIGHT` isn't tuned: provider projections for past weeks aren't stored, so the blend
with them can't be backtested yet.

## Defense breakdown

`/defense/` (API: `GET /defenses`, `GET /defenses/{team}?season=`, and `GET /defenses/week`) ranks every defense's
position groups and units across the league, from `app/services/defense_breakdown.py`:

- **Position groups**: the line (DE, DT, NT), linebackers (including OLB edge rushers, as
  nflverse lists them), corners, and safeties. Each group's stats are summed over its players
  for the team they played for that week, per team game. A group is ranked on a weighted
  average of league z-scores of the stats that measure its job: sacks, QB hits, and tackles
  for loss up front; passes defended and interceptions in the secondary. Tackles barely count,
  since lots of tackles can just mean the offense kept the ball.
- **Units**: pass rush (sack rate, sacks, QB hits), coverage (EPA per dropback, passing yards,
  interception rate allowed), run defense (yards per carry, rushing yards and TDs allowed),
  and scoring (points allowed, DST points, takeaways), from what opposing offenses did.
- **Fantasy points allowed** per game to QB, RB, WR, and TE (PPR), and the **next three
  games** with the DST model's projection, its rank that week, and the reasons.

Breakdowns are computed once per season and rebuilt when the database changes.

**Best defenses this week.** `GET /defenses/week?week=` (default: the current week) ranks every
defense for one week the way Start/sit scores them: the providers' projection blended with the
DST matchup model, with the same floor, ceiling, and `reasons`. `defenses` holds the teams still
to play, best first; `played` holds teams whose game is already final (`actual_points`, null until the score is
collected), and `on_bye` the teams off that week. The top of `/defense/` lists the best eight (Show all for the
rest), with a week picker, a Flag toggle, and an "On your team" marker for defenses on any of
your leagues' rosters. Errors: `422 invalid_week` (outside the synced weeks), `422 invalid_request`
(not a week from 1 to 18).

### Leagues, your team, and lineup

A profile holds up to **10 leagues**, each with its own name, lineup spots (0 to 5 of each), and
roster (up to 40 players). There are no accounts: the browser makes a random profile key
(32 bytes, base64url, kept in `localStorage` as `fcc.profile.v1`) and sends it with every league
request as `X-Profile-Key`. The server stores only the key's SHA-256, in
`backend/data/leagues.db` (gitignored; `LEAGUE_DB_PATH`), and every query is scoped to it, so
one profile can't see or change another's leagues. The **Profile** page (`/profile/`) adds,
renames, and removes leagues, and shows the key so the same leagues can be opened on another
device. **My team** (`/team/`) and **Start/sit** (`/start-sit/`) each have a league picker
(or take `?league=<id>`). A team saved by the earlier single-team version (`fcc.team.v1`) is
moved into a league the first time the profile loads with none.

| Request | Does |
|---|---|
| `GET /leagues` | `{"leagues": [...], "max_leagues": 10}`, oldest first |
| `POST /leagues` | Adds one: `{"name": "Work league", "slots": {"SUPERFLEX": 1}, "roster": ["4984"], "settings": {"playoff_weeks": [15, 17]}}` (missing spots and settings get the defaults). `201` |
| `GET /leagues/{id}` | One league |
| `PUT /leagues/{id}` | Replaces its name, spots, and roster (same body as `POST`); `settings` left out stay as they are. With `If-Match: "<version>"`, only if nobody has saved it since |
| `DELETE /leagues/{id}` | Removes it. `204` |

Each league also has `settings`: `playoff_weeks`, the first and last week of its fantasy
playoffs (default `[15, 17]`, 1 to 4 weeks within the regular season), set on **My team**;
`scoring` (`standard`, `half_ppr`, or `ppr`) and `teams` (2 to 32), filled in by an import and
otherwise `null`. A save that leaves `settings` out keeps them, so an older page can't wipe them;
one that sends them replaces them all. A database made before
settings gets the column on first use and reads every league as the defaults.

Each league has a `version` that goes up by one with every save (also sent as the `ETag`
header). The pages send the version they last saw as `If-Match`; if the league was saved
somewhere else since (another tab or device), the save is refused with `409 league_conflict`
and the body's `league` holds the current copy, so nothing is silently overwritten. A `PUT`
without `If-Match` replaces the league as before.

Errors: `400 invalid_if_match` (an `If-Match` that isn't a version), `401 profile_key_required`
(missing or malformed key), `404 league_not_found` (no such league on this profile),
`409 league_limit` (already 10), `409 league_conflict` (saved elsewhere since the `If-Match`
version), `503 leagues_unavailable` (the store
couldn't be read or written), `503 leagues_full` (the server holds `MAX_STORED_LEAGUES`,
default 100,000, across all profiles). The 10-league check and the insert share a transaction,
so simultaneous requests can't slip past the cap. Making and removing leagues is rate limited
(see below).

**Importing from Sleeper or ESPN** (`app/api/league_import.py`, `app/services/league_import.py`).
My team's import panel reads a league, lets you pick your team, and imports it into the league
being edited. Every route needs `X-Profile-Key`:

| Request | Does |
|---|---|
| `POST /leagues/import/sleeper-leagues` | A Sleeper user's NFL leagues this season: `{"username": "alex"}` |
| `POST /leagues/import/preview` | The league's name, our lineup spots, scoring, playoff weeks, and teams to pick from: `{"provider": "sleeper", "league_id": "1048576000000000000"}`. Saves nothing |
| `POST /leagues/{id}/import` | Imports a team: the preview's body plus `"team_id"`. Replaces the roster, lineup spots, and the settings the provider has; saves every team's roster; names the league after the provider's on its first import. Takes `If-Match` like `PUT`. Returns `{"league", "unmatched", "mates"}` |
| `GET /leagues/{id}/mates` | Every team as of the last import (`roster` in our ids, `waiver_position`, `mine`), yours first |

Sleeper's league API is public (a league in another sport is `404`). Both take `"season"`
(default the current one; it only matters for ESPN, whose league ids carry over from season to
season, and the username search). ESPN's private leagues also need `"espn_s2"` and `"swid"`; they're sent to ESPN for that request only, never
stored or logged, so syncing a private league again asks for them again. Players are matched by
id (Sleeper's are ours; a Sleeper defense's id is its team) or `espn_id`, and a defense the ids
miss by its team. Your players left off, because we don't have them (`reason: "not_in_pool"`) or
the roster already holds 40 (`"roster_full"`), are returned in `unmatched` and kept on the
league's `imported` (`provider`, `league_id`, `season`, `team_id`, `team_name`, `league_name`,
`synced`, `unmatched`), never silently dropped; other teams' rosters keep only the players we
have. A league whose scoring leaves receptions out is standard. `waiver_position` is `null` in a
FAAB league (Sleeper's `waiver_type` 2, ESPN's acquisition budget). ESPN playoff weeks follow
the league's matchup periods, so two-week matchups come out right. Lineup spots map to ours where they fit: two-position
flexes become FLEX, OP and SUPER_FLEX become SUPERFLEX, and IDP, bench, IR, and taxi spots are
left out. Teams go in a `league_mates` table, scoped to the profile and removed with the league, and
capped across all profiles (`max_mates_total`, 500,000 teams; past it an import is a `503 leagues_full`).
The import applies its settings, lineup spots, and name rule to the league as it is when saved, not
as it was before the provider was read, so a save made meanwhile isn't undone. An imported league
also feeds `/waivers`: its team count is the default league size, and every saved team's roster is
left out as owned (the availability warning goes away), and its waiver order gives each pickup's
claim odds.

Import errors: `403 espn_private_league`, `404 sleeper_league_not_found` /
`espn_league_not_found` / `sleeper_user_not_found` / `import_team_not_found` (a `team_id` not in
the league), `502 sleeper_unavailable` / `espn_unavailable`, and the league errors above.

The start/sit page's **My lineup** mode sends the chosen league's
roster and spots to `POST /start-sit/lineup`:

```json
{"roster_ids": ["4984", "6794", "9221"], "slots": {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "K": 1, "DST": 1}, "week": 11}
```

`slots` takes the same spots as `/start-sit` (0 to 5 of each). Spots are filled narrowest first
(position spots, then FLEX, then SUPERFLEX), each with the player left who has the most expected
points and fits; because each wider spot accepts everything a narrower one does, this gives the
best total (`tests/test_properties.py` checks it against brute force). Each spot names the best
benched `alternative` and how often the starter outscores them (`probability`, `confidence`);
`close_calls` lists the closest spots. FLEX and SUPERFLEX spots also explain the pick:
`contenders` is the best benched player at each position that fits (up to 3, leaving out anyone on
bye or ruled out) with how often the starter beats each, `edges` lists what separates the starter
from the `alternative` (expected points, floor, ceiling, matchup rank within each position, recent
form, Vegas team total, injury), each marked `plus` or `minus` from the starter's side, and
`summary` puts the call in a sentence. Roster ids no longer in the player pool are skipped and
returned in `missing_ids`, so a saved team keeps working. Errors: `422 invalid_lineup` (no spots),
`422 invalid_week`, `404 player_not_found` (none of the roster is in the pool).

### Flagged players

Waiver targets a profile wants to keep an eye on, up to **100**, stored with the leagues in
`leagues.db` under the same `X-Profile-Key`. The **Flagged** page (`/flagged/`) lists them once
each, narrowed by the Player finder's tags (all or any) and sorted by **Most tags** (more of the
chosen tags first, then projection), projection, or most recently flagged; finder rows and player
pages have a Flag toggle too.

| Request | Does |
|---|---|
| `GET /flags` | `{"flags": [{"player_id": "4984", "added": "2026-11-30T19:00:00Z", "note": "monitor after bye"}], "max_flags": 100}`, most recent first |
| `PUT /flags/{player_id}` | Flags a player (flagging one already flagged keeps the first time) and returns the list. An optional body `{"note": "..."}` sets the flag's private note; `""` or `null` clears it, and without a body the note stays as it is |
| `DELETE /flags/{player_id}` | Unflags, deleting the note. `204` |

Notes are up to 200 characters, trimmed to one line with single spaces, and stored and returned
as plain text; the pages always insert them as text, never as HTML. They show under the player
on the Flagged page (where the filter matches names, teams, and notes), on the player's page,
and on the Injury report. A database made before notes gets the column on first use
(`migrate()` in `app/data/league_store.py`).

Errors: `401 profile_key_required`, `404 flag_not_found`, `409 flag_limit` (already 100),
`422 invalid_request` (a note over 200 characters), `503 leagues_unavailable`, `503 flags_full`
(the server holds `MAX_STORED_FLAGS` across all profiles). Flagging and unflagging have their
own rate limit (`flag-edits`, below).

### Saved searches

A profile can save up to **20 Player finder searches**, stored with its leagues in `leagues.db`.
Each is a name, the finder's filters, and the players that matched when it was saved, so the
finder can say how many match now and how many are **new since** it was saved. The finder lists
them above its tags (save, open, rename, delete, and Mark seen, which saves the current matches);
the Flagged page lists them too, as links back into the finder. Filters are validated fields,
not a raw query string: tag keys (up to 20), `match` (`all` or `any`), `position`, and `query`
(the finder's name filter, up to 40 characters). Only the best 1,000 matches are kept with a
search; one that hit that cap doesn't claim anyone is new, since it can't tell. A search saved
under rules that have since got stricter is still listed as it was saved.

| Request | Does |
|---|---|
| `GET /searches` | `{"searches": [...], "max_searches": 20}`, oldest first |
| `POST /searches` | Saves one: `{"name": "RB2 targets", "filters": {"tags": ["committee_back", "snaps_rising"], "match": "all", "position": "RB", "query": ""}, "players": ["9221"]}` (`players`: up to 1,000 ids). `201` |
| `PUT /searches/{id}` | `{"name": "..."}` renames it; `{"filters": {...}, "players": [...]}` (always together) replaces what it searches for. What's left out stays |
| `DELETE /searches/{id}` | Removes it. `204` |

Errors: `401 profile_key_required`, `404 search_not_found`, `409 search_limit` (already 20),
`422 invalid_search` (filters without players or the other way round, or nothing to change),
`503 leagues_unavailable`,
`503 searches_full` (the server holds `MAX_STORED_SEARCHES` across all profiles). Saving,
renaming, and removing have their own rate limit (`search-edits`, below).

## Fantasy playoff schedules

`app/services/playoffs.py` grades each team's opponents in the fantasy playoff weeks, by
position, from the same defense factors as strength of schedule (fantasy points each defense
allows to the position against the league average, shrunk toward average early in the season).
Each playoff game is `easy` when the opponent is among the 8 most generous defenses of 32, `hard`
among the 8 stingiest, and `average` otherwise, the same bands as the schedule chips. The whole
stretch is the mean factor over the playoff weeks, ranked across the league, with a bye counted
as 0, since a playoff bye costs a whole week; byes are also listed in `byes`.

- **Tier lists**: `GET /tiers?playoff_weeks=15-17` adds `playoffs` to each player. The page's
  Playoff matchups toggle uses the active league's weeks (`?po=` in the link).
- **Player finder tags**: "Easy playoff schedule" (top 5 at the position, with no bye) and "Tough
  playoff schedule" (bottom 5), once there are 10+ teams to rank and until the playoffs end. `/tags`
  and `/players/compare` take `playoff_weeks` too (default 15-17); the finder and Compare send the
  active league's. A bye counts as 0, so a team with one can rank as hard despite soft opponents:
  its tag detail says so.
- **Defenses**: `GET /defenses/{team}?playoff_weeks=` (default 15-17) adds `playoffs`, each week's
  game and DST model projection, or a bye (`opponent: null`).

Errors: `422 invalid_playoff_weeks` (not `first-last`, or not 1 to 4 weeks in order within weeks 1
to 18). The Defenses page falls back to the default weeks if its league's are refused, and doesn't
wait more than a moment for the leagues before loading a breakdown. A league whose stored settings
no longer pass the rules reads as the defaults.

## Waiver wire

`GET /waivers` (and the page at `/waivers/`) ranks pickups for a profile (`X-Profile-Key`):
players not on the chosen `league`'s roster (on none of the profile's rosters without one), from
`app/services/waivers.py`. With an imported league, every team's players are left out, as of its last
import (`synced`). Without one, other teams' rosters aren't known, so the answer carries a warning
that some candidates may already be owned.

| Parameter | Default | Notes |
|---|---|---|
| `horizon` | `ros` | `ros` (rest of season) or `week` (the current week) |
| `position` | every position | `QB`, `RB`, `WR`, `TE`, `K`, or `DST` |
| `league` | none | One of the profile's leagues: its lineup spots set replacement levels, and its roster gives the `drop` |
| `teams` | the league's as imported, else 12 | 4 to 20, for replacement levels |
| `limit` | 50 | 1 to 50 |

**Pickup score.** Rest of season: projected points (schedule- and form-adjusted, as in trade
values) minus a replacement-level player at the position, not floored at 0, since most of the
wire sits below that line and the order there still matters. This week: start/sit's expected
points (injuries, byes, matchup, and the K/DST models count; players on bye or whose game is over
are left out) minus the week's replacement level, from the same lineup fill over the providers'
projections for that week, so streaming QBs, kickers, and defenses don't bury every RB, WR, and
TE. `over_replacement` is that difference for either horizon. Then bonuses, in points per game, for signs of a growing role that projections
are slow to catch (`BONUSES`): an **opening** (a teammate at the same position who outscored the
player this season is Out or on IR on the latest injury report, and the player isn't out
himself) 2.0, **Snaps rising** 1.5,
**Trending adds** 1.0, and a **Hot streak** 0.75. Rest of season, a bonus counts for up to 4 of
the games left; for the week, once. Each candidate has `reasons` (projection, opening, tags,
schedule, injury), each marked `plus`, `minus`, or `neutral`. Only the best 200 unrostered
players by projection are scored.

**Tiers.** Each candidate's `tier` groups pickups worth about the same: breaks go where the score
drops sharply, with the tier lists' method, over the 50 best available for the horizon and position
(so `limit` doesn't move them).

**Claim odds.** An imported league with a waiver order also has `waiver_order` (your `position` of
`teams`), and each candidate a `claim`: the estimated `chance` your claim goes through (to the
nearest 5%), `teams_ahead`, and up to 3 `rivals` likeliest to want him. The chance is that no team
ahead of you claims him (`app/services/waiver_claims.py`):

- Each team ahead ranks the available players by **demand** (ESPN roster rate plus 5 x today's gain,
  halved for kickers and defenses, which people swap without spending a claim) times 1 + **need**
  (what he'd add to its best lineup, as a share of his projection, at most 0.5).
- It spends its one claim on its first choice 35% of the time, its second 21%, and so on by 0.6 for
  8 players; about 1 time in 7 it claims nobody.
- With any team ahead the chance is at most 95%; with first claim it's 100%.

Those weights are judgments, not fitted to past claims (no provider publishes them), so read the
result as likely, even, or unlikely. Without collected roster rates, the pickup order stands in for
demand. A FAAB league has no waiver order: `claim` is `null`, with a warning.

**Drop.** With `league`: the bench player (not in the best lineup by rest-of-season projection)
with the least rest-of-season value whose loss still leaves as full a lineup in every remaining
week (byes sit out, as do players on IR every week and players listed Out this week only), so a
backup who covers a bye is kept. `null` when every bench player is needed, or there's no bench,
with a warning saying so.

The page filters by horizon, position, league size, and league, and to flagged players (a view
of the same list); filters are kept in the link. Errors: `401 profile_key_required`,
`404 league_not_found`, `422 invalid_request`, `503 leagues_unavailable`.

## Injury report

`GET /injuries?week=10` lists fantasy players on a week's injury report (the latest by default),
built from the collected `injuries` table (`python -m app.data.collect --datasets injuries`) and
matched to our players through `players.espn_id`. A player is on a week's report with a game
status (Out, Doubtful, Questionable) or when they missed or were limited in practice with an
injury (rest days don't count). They're **`new`** when they weren't on their team's previous
report, the week before or before the team's bye, so a bye doesn't make everyone new; each entry
also has `last_week`, the status or practice note from that report. The latest week adds players
with a synced long-term status (injured reserve, out) that teams stop reporting
(`source: "status"`). New injuries come first, then the most serious. Without a collected database
`week` is null and only synced statuses are listed. Errors: `404 no_injury_report` (no report for
that week).

The **Injury report** page (`/injuries/`) splits it into New this week and Still on the report,
filtered by team, position, week, your lineup (any of your leagues), or your flagged players.
It also says when the reports were collected, which teams haven't filed the latest week yet,
and warns when the collection is stale (see Data freshness).

## Data freshness

`GET /meta` includes `data`, built by `app/services/freshness.py` from the collected database:

- `datasets`: when each dataset was last collected (`collection_runs`), with a plain label:
  this season's run for datasets collected per season, so backfilling an older season doesn't
  make them look fresh.
- `weather_at`: when the newest game-time forecast was made (`game_weather.fetched_at`).
- `injury_report`: when the reports were collected, the latest week, each team's latest week
  (`teams`), `behind` (teams playing in the latest week whose report for it isn't in; teams on
  bye don't file), and `stale`, true when the reports were *collected* more than 2 days ago
  (`INJURY_STALE_DAYS`) while the season is under way. nflverse doesn't publish when a team
  filed, so the report's week stands in for it.

Every page lists these under its title in a **Data** disclosure (with the sync time for
projections), and calls out anything out of date. Without a collected database the lists are
empty and only the sync is shown.

## Player tags

`GET /tags` returns 37 tags for quick lookup, each with what earns it, how many players have it,
and every player's tags with the numbers behind them (`?player=<id>` for one player). The
**Player finder** page (`/finder/`) filters by them, and player profiles link to it.

| Category | Tags |
|---|---|
| Role | Slot receiver, outside receiver, deep threat, possession receiver, after-the-catch threat, screen and short-area target, alpha receiver, receiving tight end, workhorse back, committee back, pass-catching back, goal-line back, rushing QB, gunslinger, high-volume passer |
| Usage | High target share, air-yards leader, red-zone target, end-zone target, red-zone carries, third-down target, full-time snaps, part-time role, snaps rising |
| Trend | Hot streak, cold streak, boom or bust, steady producer, TD-dependent, trending adds (ESPN) |
| Status | Rookie, injury designation, on bye this week, easy or tough schedule ahead, easy or tough playoff schedule (weeks 15-17) |

Role, usage, and trend tags use the current season's regular-season games (3+ games, and 15+
targets for receiving-style tags) from `player_week_stats`, `player_game_usage`, and
`snap_counts`; they're rebuilt when the data reloads. Thresholds are in each tag's
`description` and in `app/services/tags.py`.

**Slot vs outside.** No public data charts where a receiver lines up, so it's estimated from
where and how deep they're targeted: slot receivers are thrown to between the numbers and short
(a quarter or more of targets in the middle at a 10.5-yard average depth or less, 18%+ in the
middle at 8.5 yards or less, or any 6.5-yard average depth or less); outside receivers are
thrown to near the sidelines and deeper (20% or less in the middle at 10+ yards). On 2026 data
this puts Amon-Ra St. Brown, Khalil Shakir, Zay Flowers, and Keenan Allen in the slot and
DK Metcalf, George Pickens, Chris Olave, and Matthew Golden outside. A receiver who moves
around may get neither tag.

## Errors, limits, and security

**Errors.** Every error response is JSON shaped as `{"detail": "...", "code": "..."}`.
`detail` is a readable message (a list of field errors for `422 invalid_request`); `code` is
stable for clients to branch on:

| Status | Codes |
|---|---|
| 400 | `bad_request` (including unparseable bodies), `invalid_if_match` |
| 401 | `profile_key_required` |
| 403 | `espn_private_league` (ESPN refused: add or refresh the league's cookies) |
| 404 | `not_found`, `player_not_found`, `league_not_found`, `flag_not_found`, `search_not_found`, `espn_league_not_found`, `live_draft_not_found`, `sleeper_league_not_found`, `sleeper_user_not_found`, `import_team_not_found` |
| 405 | `method_not_allowed` |
| 409 | `league_limit`, `league_conflict`, `flag_limit`, `search_limit` |
| 413 | `payload_too_large` (bodies over 256 KB) |
| 422 | `invalid_request`, `invalid_trade`, `scoring_unavailable`, `invalid_draft_slot`, `invalid_drafted`, `invalid_start_sit`, `invalid_lineup`, `invalid_week`, `invalid_playoff_weeks`, `invalid_search`, `too_many_players`, `too_few_players` |
| 429 | `rate_limited` (with a `Retry-After` header, in seconds) |
| 500 | `internal_error` (details are logged on the server, never returned) |
| 502 / 503 / 504 | `upstream_error`, `espn_unavailable`, `sleeper_unavailable`, `service_unavailable`, `leagues_unavailable`, `leagues_full`, `flags_full`, `searches_full`, `live_draft_busy`, `upstream_timeout` |

Validation errors don't echo the submitted input back. Browsers that hit a missing page get
`frontend/404.html`; API clients (no `text/html` in `Accept`) get the JSON 404.

**Rate limits.** Per client IP (an IPv6 client by its /64 network), in memory (`app/api/ratelimit.py`):

| Bucket | Applies to | Burst | Sustained |
|---|---|---|---|
| `all` | every request | 300 | 5 per second |
| `upstream` | endpoints that call outside providers (`/players/{id}/profile`) | 10 | 1 every 5 seconds |
| `league-changes` | making or removing a league (`POST /leagues`, `DELETE /leagues/{id}`) | 12 | 4 a minute |
| `league-edits` | saving a league (`PUT /leagues/{id}`) | 60 | 1 per second |
| `flag-edits` | flagging, unflagging, and notes (`PUT`/`DELETE /flags/{player_id}`) | 60 | 1 per second |
| `search-edits` | saving, changing, and removing searches (`POST /searches`, `PUT`/`DELETE /searches/{id}`) | 30 | 1 every 2 seconds |
| `live-draft-start` | connecting a live ESPN draft (`POST /draft/live`) | 6 | 3 a minute |
| `league-import` | league imports (`POST /leagues/import/...`, `POST /leagues/{id}/import`), which also count against `league-changes` | 8 | 6 a minute |

A rule can be limited to certain methods, so reading leagues only counts against `all`. The
league-change limits can be tuned with `LEAGUE_CHANGE_BURST` and `LEAGUE_CHANGES_PER_SECOND`.

Set `RATE_LIMIT_ENABLED=0` to turn them off. Behind a reverse proxy, set `TRUST_PROXY=1` so
clients are keyed on `X-Forwarded-For`. Proxies append the address they saw, so the client is
taken from the right: set `TRUSTED_PROXY_HOPS` to the number of proxies in front of the app
(default 1). Anything further left was sent by the client and is ignored. Limits are per
process, so several workers multiply them.

**Headers.** Every response sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
a referrer policy, a permissions policy, and (except on `/docs` and `/redoc`) a Content Security
Policy: scripts only from this app (no inline scripts), images only from here and
`a.espncdn.com`, fonts from Google Fonts, and API calls only to this app.

## Player profiles

`GET /players/{id}/profile` (and the page at `/player/?id=<id>`, linked from player names)
returns a player's bio, NFL career stats, college stats, and combine results:

| Part | Source | How it's fetched |
|---|---|---|
| Bio (height, weight, age, college, draft), headshot | ESPN athlete API | On demand, cached |
| NFL career stats by season | ESPN `nfl/athletes/{id}/stats` | On demand, cached |
| College stats by season | ESPN `college-football/athletes/{id}/stats` (ESPN reuses the NFL id) | On demand, cached |
| Combine results and percentiles | nflverse `combine.csv`, joined on `pfr_id` | `python -m app.data.collect --datasets combine` |
| Fallback bio (height, weight, draft) | nflverse `players` | Already collected |

Combine percentiles compare a result with every combine participant at the same position
since 2000 (for the 40, 3-cone, and shuttle, lower is better).

**Keeping ESPN safe.** A profile fetch is three ESPN requests, so they're protected at every step:

- Only players in the app's player pool can be fetched; unknown ids are a 404 before any request.
- Results are cached in `backend/data/profiles.db` for `PROFILE_TTL_HOURS` (default 24), and
  players ESPN doesn't know are cached for a week. The cache is a separate file from
  `fantasy.db`, so writes don't make the API reload player data.
- Concurrent requests for the same player share one fetch, and at most 2 fetches run at once.
- Requests use the shared rate-limited client (one request per second per host), an 8-second
  timeout, one retry, and a 2 MB response cap.
- After a failure, that player isn't retried for 10 minutes.
- The `/profile` endpoint has its own strict incoming rate limit (see above).

ESPN responses are treated as untrusted: only known fields are kept, each is type-checked
and length-capped, and headshots are only accepted from `a.espncdn.com`.

**When ESPN is unavailable**, the profile still returns 200 with what's stored locally, and
`espn` says what happened:

| `espn.status` | Meaning |
|---|---|
| `fresh` / `cached` | ESPN data included (just fetched / from the cache) |
| `stale` | ESPN failed; an older cached copy is included |
| `unavailable` | No ESPN data. `code` is `upstream_busy` or `upstream_error`; `retry_after` is in seconds |
| `not_found` | ESPN has no athlete with this id (`code: espn_player_not_found`) |
| `not_applicable` | Team defenses and players without an ESPN id |

### Usage by week

`GET /players/{id}/usage` (the profile's Usage section) is the player's role this season, week
by week, from the collected database (`app/services/usage.py`, read per request like the bio):

| Field | From | Notes |
|---|---|---|
| `snap_pct` | `snap_counts` (by `pfr_id`, regular season only) | Share of the offense's snaps |
| `targets`, `target_share` | `player_week_stats` (by `gsis_id`) | Share of the team's targets that same game (summed over the team's players) |
| `carries`, `carry_share` | `player_week_stats` | Share of the team's carries that same game |
| `air_yards`, `red_zone_targets`, `red_zone_carries` | `player_game_usage` (play-by-play) | Null where play-by-play isn't collected yet |
| `points` | `player_week_stats` | In the synced scoring |

Each week is `played` (a stat line or a snap count: a week on the field without a stat, like a
blocking tight end's, still counts, at 0 points), `missed` (the team played and the player has
neither: out, inactive, or between teams), or `bye` (the team didn't play), from the schedule;
weeks not yet played aren't listed. `callouts` name rising snaps by the Snaps rising tag's own
rule (`tags.snaps_rising`: the last 3 games 15+ points above earlier, at 50%+) on the same snap
series the tag reads (`tags.snap_share_rows`), so the chart and the tag agree, plus runs of 3 or
more games of rising snap share that add up to that gain. `available` is false without collected data, and always for kickers and defenses.
Charts draw missed games and byes as labelled gaps, never zero bars.

### Comparing players

`GET /players/compare?ids=4984&ids=6794` (the page at `/compare/?p=4984&p=6794`) puts 2 to 4
players side by side, each row from what the rest of the site already computes: rest-of-season
value (`ValuationService`, as trade values use it), points per game for the season and the last 4
games played and red-zone touches (from usage), the remaining schedule's rank (outlooks), tags
(`tags.player_tags`, as `/tags` lists them), injury status, and usage by week. `leaders` names the
best player in each row (ties share it; a row needs two values, and one everyone ties has
none); schedule ranks and red-zone touches only compare players at the same position.
Duplicate ids count once.
Errors: `422 too_many_players` (a fifth), `422 too_few_players` (fewer than 2 different players),
`404 player_not_found`.

## Testing

```
pip install -r requirements-dev.txt
pytest                      # everything, about a minute
pytest -m "not e2e"         # skip the browser tests
pytest -m e2e               # only the browser tests
pytest -m realdata          # only the checks against real NFL data
pytest --cov=app            # with coverage
```

| Kind | Files | What it checks |
|---|---|---|
| Unit and API | `tests/test_*.py` | Each module and endpoint, including error codes and security headers |
| Property-based | `tests/test_properties.py` | Invariants for any input (Hypothesis): every draft pick has exactly one owner, plans stay consistent, the rate limiter never exceeds its budget, ESPN parsing survives arbitrary JSON |
| Concurrency stress | `tests/test_stress.py` | 40 threads × 25 profile requests: the concurrency cap holds, each player is fetched once, nothing hangs; concurrent cache writers; rate-limiter accuracy under contention |
| Fuzzing | `tests/test_api_fuzz.py` | Random query strings, paths, bodies, methods, and Accept headers: never a 500, errors always `{detail, code}`, security headers always present |
| Real NFL data | `tests/realdata/` | The collected data, defense breakdown, and DST model against what actually happened, 2018-2025. History: the fewest points allowed each season, sack leaders with official totals (team sacks included), takeaway leaders, standout seasons (T.J. Watt's 22.5 sacks in 2021, Trevon Diggs' 11 interceptions, Sauce Gardner's 20 passes defended), the Dolphins' 70-20 win over Denver, 32 teams with the right game counts every season. Model: season-by-season backtests against baselines and Vegas, calibration, the weekly top five outscoring the bottom five, the easiest matchup projecting above the hardest in every real week, estimated lines against real ones, and no peeking at the game being predicted |
| End-to-end | `tests/e2e/` | The real pages in a headless browser (Playwright, using an installed Edge or Chrome): controls, keyboard focus, stale and failed loads, countdowns, text-only rendering of player data, no CSP violations or console errors |

The browser tests are hermetic: a local server with fake player and ESPN data, and every
request to another host is answered locally. They're skipped if Playwright or a browser isn't
installed. The real-data tests read `backend/data/fantasy.db` read-only and are skipped unless
2018-2026 history is collected (`python -m app.data.collect --seasons 2018-2026`). No test
contacts ESPN, Sleeper, or nflverse. If a test hangs for more than two
minutes, pytest prints every thread's stack (`faulthandler_timeout` in `pytest.ini`).
