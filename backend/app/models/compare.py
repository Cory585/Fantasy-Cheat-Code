"""Two to four players side by side (see app/services/compare.py)."""

from pydantic import BaseModel, Field

from app.models.player import Player
from app.models.tags import PlayerTag
from app.models.usage import PlayerUsage

MIN_COMPARE = 2
MAX_COMPARE = 4
RECENT_GAMES = 4  # "last 4" points per game


class ComparedPlayer(BaseModel):
    player: Player
    ros_projection: float = Field(description="Rest-of-season points, as the trade analyzer values them")
    games: int = Field(0, description="Games played this season (with collected stats)")
    ppg_season: float | None = None
    ppg_recent: float | None = Field(default=None, description=f"Points per game over the last {RECENT_GAMES} played")
    red_zone_touches: int | None = Field(default=None, description="Red-zone targets plus carries this season")
    schedule_rank: int | None = Field(default=None, description="1 = easiest remaining schedule at the position")
    schedule_teams: int = 0
    schedule_label: str | None = Field(default=None, description="easy, average, or hard")
    tags: list[PlayerTag] = Field(default_factory=list)
    usage: PlayerUsage


class PlayerComparison(BaseModel):
    players: list[ComparedPlayer] = Field(description="In the order asked for")
    # Row -> the player ids with the best value in it (ties share it). Rows: ros_projection,
    # ppg_season, ppg_recent, red_zone_touches, schedule (the easiest remaining schedule). The
    # last two only among players at the same position (see services/compare.leaders).
    leaders: dict[str, list[str]] = Field(default_factory=dict)
