"""A player's usage by week this season (see app/services/usage.py)."""

from typing import Literal

from pydantic import BaseModel, Field


class UsageWeek(BaseModel):
    week: int
    status: Literal["played", "missed", "bye"] = Field(
        description="played (stats or snaps); missed (the team played, and the player has neither: "
                    "out, inactive, or between teams); or bye (the team didn't play)")
    opponent: str | None = None
    snap_pct: float | None = Field(default=None, description="Share of the offense's snaps, 0 to 1")
    targets: int | None = None
    target_share: float | None = Field(default=None, description="Share of the team's targets that game, 0 to 1")
    carries: int | None = None
    carry_share: float | None = Field(default=None, description="Share of the team's carries that game, 0 to 1")
    air_yards: float | None = None
    red_zone_targets: int | None = None
    red_zone_carries: int | None = None
    points: float | None = Field(default=None, description="Fantasy points, in the synced scoring")


class PlayerUsage(BaseModel):
    player_id: str
    season: int | None = None
    available: bool = Field(description="Whether there's collected usage for this player (false for K and DST)")
    weeks: list[UsageWeek] = Field(default_factory=list, description="Week 1 through the latest week played")
    callouts: list[str] = Field(default_factory=list, description="Trends worth a sentence, e.g. rising snaps")
