"""How fresh each piece of collected data is, for /meta and every page's Data list.

- When each dataset was last collected: `collection_runs` (written by app.data.collect), for
  this season's run of datasets collected per season (a backfill of an older season doesn't
  count), and the newest run of the ones that aren't.
- Each team's latest injury report week: `injuries`. nflverse doesn't publish when a team
  filed, so this is the week of the report, plus when the reports were collected. Staleness
  (`stale`) is about the collection; `behind` names the teams playing in the latest week whose
  report for it isn't in yet (teams on bye don't file).
- When the newest game-time forecast was made: `game_weather.fetched_at`.

Projections and the player pool come from the sync cache, whose time /meta already reports.
"""

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.data.collect import SEASONLESS_DATASETS

log = logging.getLogger(__name__)

# The injury report is stale once its last collection is more than this many days old
# during the season (teams file Wednesday to Friday, so a fresh one is at most a few days old).
INJURY_STALE_DAYS = 2

# Plain names for the datasets app.data.collect records, in the order the Data list shows them.
DATASET_LABELS = {
    "injuries": "Injury report",
    "weather": "Weather forecasts",
    "espn_market": "ESPN market (ADP, adds, drops)",
    "games": "Schedule and Vegas lines",
    "player_week_stats": "Weekly player stats",
    "snap_counts": "Snap counts",
    "team_week_stats": "Team stats",
    "playcalling": "Play-by-play",
    "players": "Player IDs",
    "teams": "Teams",
    "combine": "Combine results",
}


@dataclass(frozen=True)
class Freshness:
    season: int | None = None
    collected: dict[str, str] = field(default_factory=dict)  # dataset -> ISO time, newest run
    injury_weeks: dict[str, int] = field(default_factory=dict)  # team -> latest report week
    weather_at: str | None = None  # when the newest forecast was made

    def injuries_age_days(self, now: datetime) -> float | None:
        collected = _parse(self.collected.get("injuries"))
        return (now - collected).total_seconds() / 86400 if collected else None

    def as_meta(self, now: datetime, in_season: bool,
                playing: Callable[[int], set[str] | None] = lambda week: None) -> dict:
        """The `data` part of /meta. `playing(week)` gives the teams with a game that week
        (None without a schedule, when every team counts)."""
        age = self.injuries_age_days(now)
        datasets = [{"dataset": key, "label": label, "collected_at": self.collected[key]}
                    for key, label in DATASET_LABELS.items() if key in self.collected]
        latest = max(self.injury_weeks.values(), default=None)
        behind = []
        if latest is not None:
            teams = playing(latest)
            behind = sorted(team for team, week in self.injury_weeks.items()
                            if week < latest and (teams is None or team in teams))
        return {
            "datasets": datasets,
            "weather_at": self.weather_at,
            "injury_report": {
                "collected_at": self.collected.get("injuries"),
                "latest_week": latest,
                "teams": dict(sorted(self.injury_weeks.items())),
                "behind": behind,
                "stale": bool(in_season and age is not None and age > INJURY_STALE_DAYS),
            },
        }


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def load_freshness(conn: sqlite3.Connection, season: int | None) -> Freshness:
    """What the collected database says about itself. Each part is skipped (and logged) if its
    table is missing, as in a database collected before it existed."""
    collected: dict[str, str] = {}
    try:
        # Datasets collected per season (stats, injuries) use this season's run, so backfilling
        # an older season doesn't make them look fresh; ones that aren't (SEASONLESS_DATASETS:
        # combine, teams...) record whichever season they ran for, so take the newest run.
        for dataset, season_run, ran_at in conn.execute(
                "SELECT dataset, season, ran_at FROM collection_runs ORDER BY ran_at"):
            if dataset in SEASONLESS_DATASETS or season_run == season:
                collected[dataset] = ran_at  # oldest first, so the newest wins
    except sqlite3.OperationalError as error:
        log.info("No collection runs recorded: %s", error)
    injury_weeks: dict[str, int] = {}
    weather_at = None
    if season is not None:
        try:
            for team, week in conn.execute(
                    "SELECT team, MAX(week) FROM injuries WHERE season = ? AND season_type = 'REG' GROUP BY team",
                    (season,)):
                injury_weeks[team] = week
        except sqlite3.OperationalError as error:
            log.info("No injury reports collected: %s", error)
        try:
            (weather_at,) = conn.execute(
                "SELECT MAX(fetched_at) FROM game_weather WHERE season = ?", (season,)).fetchone()
        except sqlite3.OperationalError as error:
            log.info("No weather collected: %s", error)
    return Freshness(season=season, collected=collected, injury_weeks=injury_weeks, weather_at=weather_at)
