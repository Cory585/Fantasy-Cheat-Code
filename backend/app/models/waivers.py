"""Waiver wire pickups (see app/services/waivers.py)."""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.player import Player
from app.models.start_sit import Reason


class WaiverCandidate(BaseModel):
    player: Player
    rank: int = Field(description="1 = the best pickup in this list")
    score: float = Field(description="What's ranked: projected points over replacement plus pickup bonuses")
    projection: float = Field(description="Rest-of-season points (schedule- and form-adjusted), or the week's")
    over_replacement: float | None = Field(
        default=None, description="Rest of season: projection minus a replacement-level player at the position")
    bonus: float = Field(description="Points added for an opening, rising snaps, trending adds, or a hot streak")
    opening: str | None = Field(default=None, description="The injured teammate whose work is up for grabs")
    reasons: list[Reason] = Field(description="Why, in plain language, each marked plus, minus, or neutral")


class DropSuggestion(BaseModel):
    player: Player
    projection: float = Field(description="Rest-of-season points")
    reason: str


class WaiverReport(BaseModel):
    horizon: Literal["ros", "week"]
    week: int = Field(description="The week ranked (horizon=week), or the first week counted (ros)")
    position: str | None = None
    teams: int
    league_id: str | None = Field(default=None, description="The league whose roster the drop comes from")
    excluded: int = Field(description="Players left out because they're on one of the profile's rosters")
    candidates: list[WaiverCandidate]
    drop: DropSuggestion | None = Field(
        default=None, description="With a league: its bench player with the least rest-of-season value that "
                                  "isn't needed to field a full lineup in a bye week")
    warnings: list[str] = Field(default_factory=list)
