"""Sleeper data source (https://docs.sleeper.com).

Free, no auth. Sleeper asks that the full player dump (/players/nfl, ~15 MB) be
fetched at most once per day, so it is only pulled by the sync job.
The projections endpoint is undocumented and may change.
"""

from app.data.sources.http import RateLimitedClient
from app.models.player import Position
from app.models.trade import ScoringFormat

API = "https://api.sleeper.app/v1"
PROJECTIONS_API = "https://api.sleeper.app/projections/nfl"

# Sleeper calls team defenses "DEF"; their player_id is the team abbreviation.
POSITION_MAP = {
    "QB": Position.QB,
    "RB": Position.RB,
    "WR": Position.WR,
    "TE": Position.TE,
    "K": Position.K,
    "DEF": Position.DST,
}

POINTS_FIELD = {
    ScoringFormat.STANDARD: "pts_std",
    ScoringFormat.HALF_PPR: "pts_half_ppr",
    ScoringFormat.PPR: "pts_ppr",
}


class SleeperSource:
    def __init__(self, client: RateLimitedClient):
        self._client = client

    # ---------- Leagues (public; used by league import) ----------
    # Sleeper answers 200 with `null` for a league or user that doesn't exist.

    def league(self, league_id: str) -> dict | None:
        """A league's name, season, roster_positions, scoring_settings, and settings."""
        return self._client.get_json(f"{API}/league/{league_id}")

    def league_rosters(self, league_id: str) -> list[dict]:
        """Each team's roster: roster_id, owner_id, players, reserve, settings.waiver_position."""
        return self._client.get_json(f"{API}/league/{league_id}/rosters") or []

    def league_users(self, league_id: str) -> list[dict]:
        """The league's members: user_id, display_name, metadata.team_name."""
        return self._client.get_json(f"{API}/league/{league_id}/users") or []

    def user(self, username: str) -> dict | None:
        return self._client.get_json(f"{API}/user/{username}")

    def user_leagues(self, user_id: str, season: int) -> list[dict]:
        return self._client.get_json(f"{API}/user/{user_id}/leagues/nfl/{season}") or []

    def nfl_state(self) -> dict:
        """Current season and week, e.g. {"season": "2026", "week": 9, ...}."""
        return self._client.get_json(f"{API}/state/nfl")

    def players(self) -> dict[str, dict]:
        """All NFL players keyed by Sleeper player_id."""
        return self._client.get_json(f"{API}/players/nfl")

    def weekly_projections(self, season: int, week: int) -> list[dict]:
        params = [("season_type", "regular")] + [("position[]", p) for p in POSITION_MAP]
        return self._client.get_json(f"{PROJECTIONS_API}/{season}/{week}", params=params)

    def weekly_points(
        self,
        season: int,
        weeks: range,
        scoring: ScoringFormat,
        played_first_week: frozenset[str] = frozenset(),
    ) -> dict[str, dict[int, float]]:
        """Projected points per Sleeper player_id per week over `weeks`.

        `played_first_week` lists teams whose game in the first week is already final;
        their projections for that week are skipped so finished games aren't counted.
        """
        by_player: dict[str, dict[int, float]] = {}
        for week in weeks:
            skip = played_first_week if week == weeks.start else frozenset()
            for player_id, points in parse_weekly_points(
                self.weekly_projections(season, week), scoring, skip_teams=skip
            ).items():
                by_player.setdefault(player_id, {})[week] = points
        return by_player


def ros_totals(weekly: dict[str, dict[int, float]]) -> dict[str, float]:
    return {player_id: sum(weeks.values()) for player_id, weeks in weekly.items()}


def parse_weekly_points(
    rows: list[dict], scoring: ScoringFormat, skip_teams: frozenset[str] = frozenset()
) -> dict[str, float]:
    field = POINTS_FIELD[scoring]
    points: dict[str, float] = {}
    for row in rows:
        player_id = row.get("player_id")
        value = (row.get("stats") or {}).get(field)
        if player_id and value and row.get("team") not in skip_teams:
            points[player_id] = float(value)
    return points


def is_fantasy_relevant(raw: dict) -> bool:
    return bool(raw.get("team")) and raw.get("position") in POSITION_MAP and raw.get("active", True)
