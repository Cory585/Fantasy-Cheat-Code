"""Query parameters shared by several routes."""

import re
from typing import Annotated

from fastapi import Depends, Query
from pydantic import ValidationError

from app.api.errors import ApiError
from app.models.league import LeagueSettings


def playoff_weeks(
    playoff_weeks: str | None = Query(None, max_length=8, description="Fantasy playoff weeks, e.g. 15-17 (1 to 4 weeks)"),
) -> tuple[int, int] | None:
    """"15-17" as (15, 17), checked the way a league's playoff weeks are (None when left out)."""
    if playoff_weeks is None:
        return None
    match = re.fullmatch(r"([0-9]{1,2})-([0-9]{1,2})", playoff_weeks)
    try:
        if match is None:
            raise ValueError
        return LeagueSettings(playoff_weeks=(int(match[1]), int(match[2]))).playoff_weeks
    except (ValueError, ValidationError):
        raise ApiError(422, "invalid_playoff_weeks",
                       "Playoff weeks must be 1 to 4 weeks within the regular season, e.g. 15-17.") from None


PlayoffWeeks = Annotated[tuple[int, int] | None, Depends(playoff_weeks)]
