from fastapi import APIRouter, Depends, Path, Query

from app.api.dependencies import get_defense_breakdowns, get_player_repository, get_start_sit_advisor
from app.api.errors import ApiError
from app.api.params import PlayoffWeeks
from app.data.repository import PlayerRepository
from app.models.defense import DefenseBreakdown, DefenseLeague, WeekDefenses
from app.models.player import Position
from app.models.start_sit import GameStatus
from app.services.defense_breakdown import (
    DefenseBreakdowns,
    LeagueDefenses,
    NoDefenseData,
    playoff_games,
    upcoming_games,
)
from app.services.playoffs import DEFAULT_WEEKS
from app.services.start_sit import StartSitAdvisor, StartSitError

router = APIRouter(prefix="/defenses", tags=["defenses"])

SEASON = Query(None, ge=1999, le=2100, description="Default: the latest season with team stats")


def _league(breakdowns: DefenseBreakdowns, season: int | None) -> LeagueDefenses:
    try:
        return breakdowns.get(season)
    except NoDefenseData as error:
        raise ApiError(404, "no_defense_data", str(error)) from None


@router.get("", response_model=DefenseLeague)
def league(
    season: int | None = SEASON,
    breakdowns: DefenseBreakdowns = Depends(get_defense_breakdowns),
) -> DefenseLeague:
    """Every team defense with its position-group ranks, points allowed, and DST points per game."""
    return _league(breakdowns, season).league()


# Fixed paths go before /{team}.
@router.get("/week", response_model=WeekDefenses)
def best_this_week(
    week: int | None = Query(None, ge=1, le=18, description="Default: the current week"),
    repo: PlayerRepository = Depends(get_player_repository),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
) -> WeekDefenses:
    """Every defense ranked for one week by start/sit expected points: the providers' projection
    blended with the DST matchup model, with the same reasons start/sit gives. Games already
    final are listed apart with their actual points, and teams on bye by abbreviation."""
    try:
        week = advisor.check_week(week)
    except StartSitError as error:
        raise ApiError(422, error.code, str(error)) from None
    ranked = advisor.rank(repo.list(Position.DST), week)
    return WeekDefenses(
        season=advisor.season, week=week,
        defenses=[pw for pw in ranked if pw.status == GameStatus.UPCOMING],
        played=[pw for pw in ranked if pw.status == GameStatus.PLAYED],
        on_bye=sorted(pw.player.team for pw in ranked if pw.status == GameStatus.BYE and pw.player.team),
    )


@router.get("/{team}", response_model=DefenseBreakdown)
def team_breakdown(
    team: str = Path(pattern=r"^[A-Za-z]{2,3}$", description="Team abbreviation, e.g. PIT"),
    season: int | None = SEASON,
    playoff_span: PlayoffWeeks = None,
    breakdowns: DefenseBreakdowns = Depends(get_defense_breakdowns),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
) -> DefenseBreakdown:
    """One defense, position group by position group (DL, LB, CB, S), with each stat's league
    rank, how its units hold up (pass rush, coverage, run defense, scoring), fantasy points it
    allows by position, its next games' DST projections, and its fantasy playoff weeks
    (`playoff_weeks`, default 15-17) with their DST projections or byes."""
    data = _league(breakdowns, season)
    team = team.upper()
    if team not in data.teams:
        raise ApiError(404, "team_not_found", f"No {data.season} defense stats for '{team}'.")
    upcoming, playoffs = [], []
    weeks = playoff_span or DEFAULT_WEEKS
    if advisor.matchups.season == data.season:
        upcoming = upcoming_games(advisor.matchups, team, advisor.current_week)
        playoffs = playoff_games(advisor.matchups, team, weeks)
    return data.breakdown(team, upcoming, playoffs, weeks)
