"""Fantasy playoff schedules: each team's opponents in the playoff weeks, graded by position."""

from enum import Enum

from pydantic import BaseModel, Field


class Grade(str, Enum):
    EASY = "easy"
    AVERAGE = "average"
    HARD = "hard"


class PlayoffGame(BaseModel):
    week: int
    opponent: str | None = Field(default=None, description="None: on bye that week")
    home: bool | None = None
    rank: int | None = Field(default=None, description="Opponent's rank against the position; 1 = allows the most")
    teams: int = 0
    grade: Grade | None = Field(default=None, description="easy (top 8 of 32), hard (bottom 8), or average")


class PlayoffSchedule(BaseModel):
    weeks: tuple[int, int] = Field(description="First and last playoff week")
    games: list[PlayoffGame] = Field(description="One per playoff week, byes included")
    factor: float | None = Field(
        default=None, description="Mean over the playoff weeks of the opponents' points allowed vs league average "
                                  "(>1 = easier); a bye counts as 0")
    rank: int | None = Field(default=None, description="1 = easiest playoff schedule at the position")
    teams: int = 0
    grade: Grade | None = None
    byes: list[int] = Field(default_factory=list, description="Playoff weeks the team is off")
