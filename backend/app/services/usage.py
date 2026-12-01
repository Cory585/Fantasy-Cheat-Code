"""Each player's role by week this season: snap share, target and carry share, air yards,
red-zone work, and fantasy points, with the weeks he missed or was on bye marked.

Read from the collected database (`fantasy.db`), opened read-only per call like
LocalPlayerData, and joined as the tags are:

- `players` links our player (`espn_id`) to nflverse's `gsis_id` and PFR's `pfr_id`.
- `player_week_stats` (gsis_id): targets, carries, points. A team's totals for a game are the
  sums over every player of that team in that week, so shares are of the same game's totals.
- `player_game_usage` (gsis_id): air yards and red-zone targets and carries, from play-by-play.
- `snap_counts` (pfr_id): offense snap share.
- `games`: which weeks the team played, so a week without his stats is "missed", and a week
  his team didn't play is "bye".

Rising snaps are called out by the Snaps rising tag's own rule (`tags.snaps_rising`), so the
chart and the tag always agree.
"""

import json
import logging
import sqlite3
from collections import defaultdict
from pathlib import Path

from app.models.player import Player, Position
from app.models.trade import ScoringFormat
from app.models.usage import PlayerUsage, UsageWeek
from app.services.tags import RECENT_GAMES, snaps_rising

log = logging.getLogger(__name__)

# Positions whose usage means something: K and DST don't take snaps as a share of the offense.
USAGE_POSITIONS = frozenset({Position.QB, Position.RB, Position.WR, Position.TE})
# "Up N weeks in a row" needs at least this many rises in a row.
STREAK_WEEKS = 3


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _points(scoring: ScoringFormat, std: float | None, ppr: float | None) -> float:
    std, ppr = std or 0.0, ppr or 0.0
    if scoring == ScoringFormat.PPR:
        return ppr
    if scoring == ScoringFormat.STANDARD:
        return std
    return (std + ppr) / 2


def callouts(weeks: list[UsageWeek]) -> list[str]:
    """Sentences about the trend in a player's snaps, from his weeks in order."""
    played = [w for w in weeks if w.status == "played" and w.snap_pct is not None]
    snaps = [w.snap_pct for w in played]
    out = []
    rising = snaps_rising(snaps)
    if rising:
        out.append(f"Snap share is up from {_pct(rising[0])} to {_pct(rising[1])} over the last "
                   f"{RECENT_GAMES} games (the Snaps rising tag).")
    # The latest run of games where his snap share went up each time.
    streak = 0
    for before, after in zip(reversed(snaps[:-1]), reversed(snaps[1:])):
        if after > before:
            streak += 1
        else:
            break
    if streak >= STREAK_WEEKS:
        start, end = snaps[-streak - 1], snaps[-1]
        out.append(f"Snap share up {streak} games in a row ({_pct(start)} → {_pct(end)}).")
    return out


class UsageData:
    """Usage by week from `fantasy.db`. Without the database (or its tables), a player's usage
    is `available: false` with no weeks."""

    def __init__(self, database_path: Path | None, season: int | None, scoring: ScoringFormat = ScoringFormat.PPR):
        self._path = database_path
        self._season = season
        self._scoring = scoring

    def usage(self, player: Player) -> PlayerUsage:
        empty = PlayerUsage(player_id=player.id, season=self._season, available=False)
        if player.position not in USAGE_POSITIONS or not player.espn_id or self._season is None:
            return empty
        if not self._path or not self._path.exists():
            return empty
        try:
            conn = sqlite3.connect(f"file:{self._path}?mode=ro", uri=True, timeout=2)
            try:
                weeks = self._weeks(conn, player)
            finally:
                conn.close()
        except sqlite3.Error as error:  # missing tables, locked or corrupt file
            log.warning("Couldn't read usage for %s: %s", player.id, error)
            return empty
        if not weeks:
            return empty
        return PlayerUsage(player_id=player.id, season=self._season, available=True, weeks=weeks,
                           callouts=callouts(weeks))

    def _weeks(self, conn: sqlite3.Connection, player: Player) -> list[UsageWeek]:
        row = conn.execute("SELECT gsis_id, pfr_id FROM players WHERE espn_id = ? ORDER BY rookie_season DESC LIMIT 1",
                           (player.espn_id,)).fetchone()
        if row is None or not row[0]:
            return []
        gsis, pfr = row
        season = self._season

        stats: dict[int, dict] = {}
        for week, team, opponent, std, ppr, raw in conn.execute(
                """SELECT week, team, opponent, fantasy_points, fantasy_points_ppr, stats FROM player_week_stats
                   WHERE gsis_id = ? AND season = ? AND season_type = 'REG'""", (gsis, season)):
            try:
                line = json.loads(raw)
            except (TypeError, ValueError):
                line = {}
            stats[week] = {"team": team, "opponent": opponent, "points": round(_points(self._scoring, std, ppr), 1),
                           "targets": int(line.get("targets") or 0), "carries": int(line.get("carries") or 0)}
        if not stats:
            return []

        # Each of his teams' targets and carries by week, for shares of the same game.
        teams = {s["team"] for s in stats.values() if s["team"]}
        totals: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0])
        if teams:
            marks = ",".join("?" * len(teams))
            for team, week, raw in conn.execute(
                    f"""SELECT team, week, stats FROM player_week_stats
                        WHERE season = ? AND season_type = 'REG' AND team IN ({marks})""",  # noqa: S608 - only placeholders
                    (season, *teams)):
                try:
                    line = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                total = totals[(team, week)]
                total[0] += int(line.get("targets") or 0)
                total[1] += int(line.get("carries") or 0)

        play_by_play: dict[int, tuple] = {}
        try:
            for week, air, rz_targets, rz_carries in conn.execute(
                    """SELECT week, air_yards, red_zone_targets, red_zone_carries FROM player_game_usage
                       WHERE gsis_id = ? AND season = ? AND season_type = 'REG'""", (gsis, season)):
                play_by_play[week] = (air, rz_targets, rz_carries)
        except sqlite3.OperationalError:
            pass  # collected before play-by-play usage existed

        snaps: dict[int, float] = {}
        if pfr:
            for week, pct in conn.execute(
                    """SELECT week, offense_pct FROM snap_counts
                       WHERE pfr_id = ? AND season = ? AND game_id LIKE ? AND offense_pct IS NOT NULL""",
                    (pfr, season, f"{season}_%")):
                snaps[week] = pct if pct <= 1 else pct / 100

        # Weeks his team played, from the schedule: the team he played for that week, else his
        # current team (for weeks he missed).
        schedule: dict[str, dict[int, tuple[str, bool]]] = defaultdict(dict)  # team -> week -> (opponent, played)
        for week, away, home, away_score, home_score in conn.execute(
                """SELECT week, away_team, home_team, away_score, home_score FROM games
                   WHERE season = ? AND game_type = 'REG'""", (season,)):
            played = away_score is not None and home_score is not None
            schedule[home][week] = (away, played)
            schedule[away][week] = (home, played)

        last = max([*stats, *(w for t in schedule.values() for w, (_, done) in t.items() if done)], default=0)
        weeks = []
        for week in range(1, last + 1):
            if week in stats:
                s = stats[week]
                targets, carries = totals.get((s["team"], week), (0, 0))
                air, rz_targets, rz_carries = play_by_play.get(week, (None, None, None))
                weeks.append(UsageWeek(
                    week=week, status="played", opponent=s["opponent"], snap_pct=snaps.get(week),
                    targets=s["targets"], target_share=round(s["targets"] / targets, 3) if targets else None,
                    carries=s["carries"], carry_share=round(s["carries"] / carries, 3) if carries else None,
                    air_yards=air, red_zone_targets=rz_targets, red_zone_carries=rz_carries, points=s["points"]))
                continue
            team = _team_for(week, stats, player.team)
            game = schedule.get(team, {}).get(week)
            if game is None:
                weeks.append(UsageWeek(week=week, status="bye"))
            elif game[1]:
                weeks.append(UsageWeek(week=week, status="missed", opponent=game[0]))
            # A game not played yet isn't a week of usage, missed or not.
        return weeks


def _team_for(week: int, stats: dict[int, dict], current: str) -> str:
    """The team he was on in a week he has no stats for: the team from his nearest earlier
    game, else his nearest later one, else his current team."""
    earlier = [w for w in stats if w < week]
    if earlier:
        return stats[max(earlier)]["team"] or current
    later = [w for w in stats if w > week]
    if later:
        return stats[min(later)]["team"] or current
    return current
