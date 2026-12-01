"""Players flagged on a profile: waiver targets someone wants to keep an eye on."""

from pydantic import BaseModel, Field

MAX_FLAGS = 100


class Flag(BaseModel):
    player_id: str
    added: str = Field(description="When it was flagged, ISO 8601, UTC")


class FlagList(BaseModel):
    flags: list[Flag] = Field(description="Most recently flagged first")
    max_flags: int = MAX_FLAGS
