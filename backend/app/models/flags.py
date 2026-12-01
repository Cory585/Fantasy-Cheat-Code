"""Players flagged on a profile: waiver targets someone wants to keep an eye on."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_FLAGS = 100
MAX_NOTE = 200


class Flag(BaseModel):
    player_id: str
    added: str = Field(description="When it was flagged, ISO 8601, UTC")
    note: str | None = Field(None, description="The profile's private note on the player, if any")


class FlagInput(BaseModel):
    """The optional body of `PUT /flags/{player_id}`. Sending `note` sets it; an empty or
    blank note (or null) clears it. Without a body, the flag's note is left as it is."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = None

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # One line, single spaces: it's shown under a name, and stored as plain text.
        value = " ".join(value.split())
        if len(value) > MAX_NOTE:
            raise ValueError(f"A note can be up to {MAX_NOTE} characters.")
        return value or None


class FlagList(BaseModel):
    flags: list[Flag] = Field(description="Most recently flagged first")
    max_flags: int = MAX_FLAGS
