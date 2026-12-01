"""Game environment models: weather and dome badges, and Vegas lines (see app/services/game_environment.py)."""

from typing import Literal

from pydantic import BaseModel, Field


class GameBadge(BaseModel):
    kind: Literal["wind", "rain", "snow", "dome"]
    label: str = Field(description="Short text for the badge, e.g. 'Wind 18 mph'")
    detail: str = Field(description="What it means, for a tooltip, e.g. 'Winds of 15+ mph cut passing and kicking.'")


class GameEnvironment(BaseModel):
    total: float | None = Field(default=None, description="Vegas over/under for the game")
    badges: list[GameBadge] = Field(default_factory=list, description="Only conditions past a threshold")
    forecast_at: str | None = Field(default=None, description="When the forecast was made (ISO 8601), if outdoors")


class WeekGame(BaseModel):
    """One game of the week, for the Game environment list."""

    away: str
    home: str
    gameday: str | None = None
    total: float | None = None
    favorite: str | None = Field(default=None, description="The team Vegas favors, if there's a spread")
    spread: float | None = Field(default=None, description="Points the favorite is favored by")
    environment: GameEnvironment


class WeekEnvironment(BaseModel):
    week: int
    by_total: list[WeekGame] = Field(description="Games with a Vegas total, highest first")
    weather: list[WeekGame] = Field(description="Games with wind, rain, or snow past the thresholds, worst first")
    forecast_at: str | None = Field(default=None, description="When the latest forecast used here was made")
