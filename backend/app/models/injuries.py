"""The weekly injury report (see app/services/injury_report.py)."""

from typing import Literal

from pydantic import BaseModel, Field


class InjuryEntry(BaseModel):
    player_id: str
    status: str | None = Field(None, description="Game status: Out, Doubtful, Questionable, or Injured reserve")
    practice: str | None = Field(None, description="e.g. Did not practice, Limited in practice")
    injury: str | None = Field(None, description="e.g. Hamstring")
    new: bool = Field(False, description="On this week's report but not last week's")
    week: int | None = Field(None, description="The report this comes from: earlier than the week shown for a "
                                               "team that hasn't filed that week's report yet (or is on bye)")
    last_week: str | None = Field(None, description="Status or practice note on last week's report")
    source: Literal["report", "status"] = Field(
        "report", description="report: the week's injury report; status: the synced injury status (e.g. IR)")


class InjuryReport(BaseModel):
    season: int | None
    week: int | None = Field(description="The report shown (null without a collected injury report)")
    weeks: list[int] = Field(description="Weeks with a report, oldest first")
    players: list[InjuryEntry] = Field(description="New injuries first, then the most serious")
