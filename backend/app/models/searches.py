"""Player finder searches saved on a profile ("RB2 targets": Committee back + Snaps rising)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.league import PlayerId
from app.models.player import Position

MAX_SEARCHES = 20
MAX_SEARCH_NAME = 40
MAX_SEARCH_TAGS = 20
MAX_SEARCH_QUERY = 40  # as the finder's name filter (frontend/finder/finder.js)
# The players matching when it was saved, so the finder can say how many are new since.
MAX_SEARCH_PLAYERS = 1000
SEARCH_ID_PATTERN = r"^[A-Za-z0-9_-]{8,32}$"

TagKey = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,40}$")]


class SearchFilters(BaseModel):
    """The finder's state, as in its URL: ?tag=slot,deep_threat&match=any&pos=WR&q=smith."""

    model_config = ConfigDict(extra="forbid")

    tags: list[TagKey] = Field(default_factory=list, max_length=MAX_SEARCH_TAGS)
    match: Literal["all", "any"] = "all"
    position: Position | None = None
    query: str = Field("", max_length=MAX_SEARCH_QUERY)

    @field_validator("tags")
    @classmethod
    def _unique_tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        return " ".join(value.split())


def _clean_name(value: str) -> str:
    """One line, single spaces, then the length check, so only what's saved counts (as with
    flag notes)."""
    value = " ".join(value.split())
    if not value:
        raise ValueError("A saved search needs a name.")
    if len(value) > MAX_SEARCH_NAME:
        raise ValueError(f"A search's name can be up to {MAX_SEARCH_NAME} characters.")
    return value


class SearchInput(BaseModel):
    """What a client sends to save a search."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=4 * MAX_SEARCH_NAME)  # checked again once cleaned
    filters: SearchFilters
    players: list[PlayerId] = Field(default_factory=list, max_length=MAX_SEARCH_PLAYERS)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _clean_name(value)


class SearchUpdate(BaseModel):
    """A change to a saved search: a new name, and/or its filters and players (sent together,
    since the players are the ones matching those filters). What's left out stays as it is."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=4 * MAX_SEARCH_NAME)  # checked again once cleaned
    filters: SearchFilters | None = None
    players: list[PlayerId] | None = Field(None, max_length=MAX_SEARCH_PLAYERS)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)


class SavedSearch(BaseModel):
    id: str
    name: str
    filters: SearchFilters
    players: list[str] = Field(description="The players that matched when it was saved")
    created: str = Field(description="ISO 8601, UTC")
    updated: str = Field(description="ISO 8601, UTC")


class SearchList(BaseModel):
    searches: list[SavedSearch] = Field(description="Oldest first")
    max_searches: int = MAX_SEARCHES
