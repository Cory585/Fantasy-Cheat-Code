"""Waiver wire pickups (see app/services/waivers.py)."""

from typing import Literal

from pydantic import BaseModel, Field

from app.models.player import Player
from app.models.start_sit import Reason


class ClaimOdds(BaseModel):
    chance: float = Field(description="Estimated chance your claim goes through, 0 to 1 (1 = first in the order)")
    teams_ahead: int = Field(description="Teams that claim before you")
    rivals: list[str] = Field(default_factory=list, description="Teams ahead likeliest to want him, at most 3")


class WaiverOrder(BaseModel):
    """Your place in an imported league's waiver order, as of its last import."""

    position: int = Field(description="1 = first claim")
    teams: int


class WaiverCandidate(BaseModel):
    player: Player
    rank: int = Field(description="1 = the best pickup in this list")
    tier: int = Field(default=1, description="Pickups in the same tier are worth about the same; 1 is the best")
    score: float = Field(description="What's ranked: projected points over replacement plus pickup bonuses")
    projection: float = Field(description="Rest-of-season points (schedule- and form-adjusted), or the week's")
    over_replacement: float = Field(
        description="Projection minus a replacement-level player at the position (for the week, with horizon=week)")
    bonus: float = Field(description="Points added for an opening, rising snaps, trending adds, or a hot streak")
    opening: str | None = Field(default=None, description="The injured teammate whose work is up for grabs")
    reasons: list[Reason] = Field(description="Why, in plain language, each marked plus, minus, or neutral")
    claim: ClaimOdds | None = Field(default=None, description="Only for an imported league with a waiver order")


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
    synced: str | None = Field(default=None, description="When the chosen league was last imported: who is owned, "
                                                         "and the waiver order, are as of then")
    waiver_order: WaiverOrder | None = None
    candidates: list[WaiverCandidate]
    drop: DropSuggestion | None = Field(
        default=None, description="With a league: its bench player with the least rest-of-season value that "
                                  "isn't needed to field a full lineup in a bye week")
    warnings: list[str] = Field(default_factory=list)
