"""A league on someone's profile: their team in it (name, lineup spots, roster, settings)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import REGULAR_SEASON_END_WEEK
from app.models.start_sit import MAX_ROSTER, MAX_SLOT_COUNT, LineupSlot

MAX_LEAGUES = 10
MAX_NAME = 40
LEAGUE_ID_PATTERN = r"^[A-Za-z0-9_-]{8,32}$"
# The client makes this (32 random bytes, base64url) and keeps it in the browser. The server
# only stores its SHA-256, so a leaked database doesn't reveal anyone's key.
PROFILE_KEY_PATTERN = r"^[A-Za-z0-9_-]{32,128}$"

DEFAULT_SLOTS: dict[str, int] = {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "SUPERFLEX": 0, "K": 1, "DST": 1}

PlayerId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
SlotCount = Annotated[int, Field(ge=0, le=MAX_SLOT_COUNT)]
Week = Annotated[int, Field(ge=1, le=REGULAR_SEASON_END_WEEK)]

DEFAULT_PLAYOFF_WEEKS = (15, 17)
MAX_PLAYOFF_WEEKS = 4


class LeagueSettings(BaseModel):
    """How a league plays, beyond its lineup spots. Every field has a default, so a league saved
    before a setting existed reads as the default."""

    model_config = ConfigDict(extra="forbid")

    playoff_weeks: tuple[Week, Week] = Field(
        default=DEFAULT_PLAYOFF_WEEKS,
        description=f"First and last week of the fantasy playoffs, 1 to {MAX_PLAYOFF_WEEKS} weeks long")

    @model_validator(mode="after")
    def _check_playoffs(self) -> "LeagueSettings":
        first, last = self.playoff_weeks
        if not 0 <= last - first < MAX_PLAYOFF_WEEKS:
            raise ValueError(f"Playoff weeks must run forward, {MAX_PLAYOFF_WEEKS} weeks at most.")
        return self


class LeagueInput(BaseModel):
    """What a client sends to make or save a league. Missing slots keep their defaults."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    slots: dict[LineupSlot, SlotCount] = Field(default_factory=dict)
    roster: list[PlayerId] = Field(default_factory=list, max_length=MAX_ROSTER)
    settings: LeagueSettings | None = Field(
        default=None, description="Left out: defaults for a new league, unchanged when saving one")

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("A league needs a name.")
        return value

    @field_validator("roster")
    @classmethod
    def _unique_roster(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    def full_slots(self) -> dict[str, int]:
        return {**DEFAULT_SLOTS, **{slot.value: count for slot, count in self.slots.items()}}


class League(BaseModel):
    id: str
    name: str
    slots: dict[str, int]
    roster: list[str]
    settings: LeagueSettings = Field(default_factory=LeagueSettings)
    created: str = Field(description="ISO 8601, UTC")
    updated: str = Field(description="ISO 8601, UTC")
    version: int = Field(default=1, description="Goes up by one with each save; send it back in If-Match")


class LeagueList(BaseModel):
    leagues: list[League]
    max_leagues: int = MAX_LEAGUES
