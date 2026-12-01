"""Each player's role by week this season: snap share, target and carry share, air yards,
red-zone work, and fantasy points, with the weeks without a game for the player marked.

Read from the collected database (`fantasy.db`), opened read-only per call like
LocalPlayerData, and joined as the tags are (app/services/tags.py):

- `players` links our player (`espn_id`) to nflverse's `gsis_id`, by the tags' rule
  (GSIS_BY_ESPN_SQL: the newest rookie season wins).
- `snap_counts`: offense snap share, by `tags.snap_share_rows`, the series the Snaps rising
  tag reads. A week with a snap count is a week played, even with no stat line (a blocking
  tight end, a receiver who wasn't targeted).
- `player_week_stats` (gsis_id): targets, carries, points. A team's totals for a game are the
  sums over every player of that team in that week, so shares are of the same game's totals.
- `player_game_usage` (gsis_id): air yards and red-zone targets and carries, from play-by-play.
- `games`: which weeks the player's team played. A week with neither stats nor snaps when the
  team played is "missed" (out, inactive, or between teams); a week it didn't play is "bye".

Rising snaps are called out by the Snaps rising tag's own rule on the same series
(`tags.snaps_rising`), so the chart and the tag agree.
"""

import json
import logging
import sqlite3
from collections import defaultdict
from pathlib import Path

from app.models.player import Player, Position
from app.models.trade import ScoringFormat
from app.models.usage import PlayerUsage, UsageWeek
from app.services.tags import (
    RECENT_GAMES,
    SNAPS_RISING_FLOOR,
    SNAPS_RISING_GAIN,
    fantasy_points,
    pct,
    snap_share_rows,
    snaps_rising,
)

log = logging.getLogger(__name__)

# Positions whose usage means something: K and DST don't take snaps as a share of the offense.
USAGE_POSITIONS = frozenset({Position.QB, Position.RB, Position.WR, Position.TE})
# "Up N games in a row" needs at least this many rises in a row, adding up to the Snaps rising
# gain and ending at its floor, so a full-time player's 95% to 98% isn't news.
STREAK_GAMES = 3


def callouts(weeks: list[UsageWeek]) -> list[str]:
    """Sentences about the trend in a player's snaps, from the weeks in order."""
    snaps = [w.snap_pct for w in weeks if w.status == "played" and w.snap_pct is not None]
    out = []
    rising = snaps_rising(snaps)
    if rising:
        out.append(f"Snap share is up from {pct(rising[0])} to {pct(rising[1])} over the last "
                   f"{RECENT_GAMES} games (the Snaps rising tag).")
    # The latest run of games where snap share went up each time.
    streak = 0
    for before, after in zip(reversed(snaps[:-1]), reversed(snaps[1:])):
        if after > before:
            streak += 1
        else:
            break
    if streak >= STREAK_GAMES:
        start, end = snaps[-streak - 1], snaps[-1]
        if end - start >= SNAPS_RISING_GAIN and end >= SNAPS_RISING_FLOOR:
            out.append(f"Snap share up {streak} games in a row ({pct(start)} → {pct(end)}).")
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
        # The tags' rule (GSIS_BY_ESPN_SQL): the newest rookie season wins.
        row = conn.execute("SELECT gsis_id FROM players WHERE espn_id = ? ORDER BY rookie_season DESC LIMIT 1",
                           (player.espn_id,)).fetchone()
        if row is None or not row[0]:
            return []
        gsis = row[0]
        season = self._season

        stats: dict[int, dict] = {}
        for week, team, opponent, std, ppr, raw in conn.execute(
                """SELECT week, team, opponent, fantasy_points, fantasy_points_ppr, stats FROM player_week_stats
                   WHERE gsis_id = ? AND season = ? AND season_type = 'REG'""", (gsis, season)):
            try:
                line = json.loads(raw)
            except (TypeError, ValueError):
                line = {}
            stats[week] = {"team": team, "opponent": opponent,
                           "points": round(fantasy_points(self._scoring, std, ppr), 1),
                           "targets": int(line.get("targets") or 0), "carries": int(line.get("carries") or 0)}

        snaps: dict[int, tuple[str | None, float]] = {
            week: (team, share) for _gsis, week, team, share in snap_share_rows(conn, season, gsis)}
        # The team for each week the player was on the field: from the stat line, else the snaps.
        team_by_week = {week: team for week, (team, _share) in snaps.items() if team}
        team_by_week.update({week: s["team"] for week, s in stats.items() if s["team"]})
        if not team_by_week:
            return []

        totals = _team_totals(conn, season, set(team_by_week.values()))

        play_by_play: dict[int, tuple] = {}
        try:
            for week, air, rz_targets, rz_carries in conn.execute(
                    """SELECT week, air_yards, red_zone_targets, red_zone_carries FROM player_game_usage
                       WHERE gsis_id = ? AND season = ? AND season_type = 'REG'""", (gsis, season)):
                play_by_play[week] = (air, rz_targets, rz_carries)
        except sqlite3.OperationalError:
            pass  # collected before play-by-play usage existed

        schedule: dict[str, dict[int, tuple[str, bool]]] = defaultdict(dict)  # team -> week -> (opponent, played)
        for week, away, home, away_score, home_score in conn.execute(
                """SELECT week, away_team, home_team, away_score, home_score FROM games
                   WHERE season = ? AND game_type = 'REG'""", (season,)):
            played = away_score is not None and home_score is not None
            schedule[home][week] = (away, played)
            schedule[away][week] = (home, played)

        last = max([*team_by_week, *(w for t in schedule.values() for w, (_, done) in t.items() if done)], default=0)
        weeks = []
        for week in range(1, last + 1):
            if week in team_by_week:
                team = team_by_week[week]
                line = stats.get(week)
                game = schedule.get(team, {}).get(week)
                targets, carries = (line["targets"], line["carries"]) if line else (0, 0)  # on the field, no stats
                team_targets, team_carries = totals.get((team, week), (0, 0))
                air, rz_targets, rz_carries = play_by_play.get(week, (None, None, None))
                weeks.append(UsageWeek(
                    week=week, status="played",
                    opponent=line["opponent"] if line else (game[0] if game else None),
                    snap_pct=snaps[week][1] if week in snaps else None,
                    targets=targets, target_share=round(targets / team_targets, 3) if team_targets else None,
                    carries=carries, carry_share=round(carries / team_carries, 3) if team_carries else None,
                    air_yards=air, red_zone_targets=rz_targets, red_zone_carries=rz_carries,
                    points=line["points"] if line else 0.0))
                continue
            game = schedule.get(_team_for(week, team_by_week, player.team), {}).get(week)
            if game is None:
                weeks.append(UsageWeek(week=week, status="bye"))
            elif game[1]:
                weeks.append(UsageWeek(week=week, status="missed", opponent=game[0]))
            # A game not played yet isn't a week of usage, missed or not.
        return weeks


def _team_totals(conn: sqlite3.Connection, season: int, teams: set[str]) -> dict[tuple[str, int], tuple[int, int]]:
    """(targets, carries) for each of these teams' games, summed over their players."""
    totals: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0])
    if not teams:
        return {}
    marks = ",".join("?" * len(teams))
    for team, week, raw in conn.execute(
            f"""SELECT team, week, stats FROM player_week_stats
                WHERE season = ? AND season_type = 'REG' AND team IN ({marks})""",  # noqa: S608 - only placeholders
            (season, *sorted(teams))):
        try:
            line = json.loads(raw)
        except (TypeError, ValueError):
            continue
        total = totals[(team, week)]
        total[0] += int(line.get("targets") or 0)
        total[1] += int(line.get("carries") or 0)
    return {key: (t, c) for key, (t, c) in totals.items()}


def _team_for(week: int, team_by_week: dict[int, str], current: str) -> str:
    """The team to check for a week the player has neither stats nor snaps: the team from the
    nearest earlier game played, else the nearest later one, else the current team."""
    earlier = [w for w in team_by_week if w < week]
    if earlier:
        return team_by_week[max(earlier)]
    later = [w for w in team_by_week if w > week]
    if later:
        return team_by_week[min(later)]
    return current
