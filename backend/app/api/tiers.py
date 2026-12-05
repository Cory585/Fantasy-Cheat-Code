"""Tier lists: players at a position grouped where projected points drop sharply."""

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_start_sit_advisor, get_tier_service
from app.api.errors import ApiError
from app.api.params import PlayoffWeeks
from app.models.player import Player, Position
from app.models.start_sit import GameStatus
from app.models.tiers import TierList
from app.services.playoffs import playoff_schedules
from app.services.start_sit import StartSitAdvisor, StartSitError
from app.services.tiers import TierService, WeekMatchup

router = APIRouter(prefix="/tiers", tags=["tiers"])

TierPosition = Literal["QB", "RB", "WR", "TE", "K", "DST", "FLEX"]


@router.get("", response_model=TierList)
def tiers(
    position: TierPosition = Query(..., description="A position, or FLEX for RB, WR, and TE ranked together"),
    horizon: Literal["ros", "week"] = Query("ros", description="Rest of season, or one week"),
    week: int | None = Query(None, ge=1, le=18, description="With horizon=week. Default: the current week"),
    teams: int = Query(12, ge=4, le=20, description="League size: sets how deep the list goes"),
    depth: int | None = Query(None, ge=1, le=300, description="Players to tier (default: scaled to league size)"),
    playoff_span: PlayoffWeeks = None,
    service: TierService = Depends(get_tier_service),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
) -> TierList:
    """Players at a position in tiers: players in the same tier are roughly interchangeable,
    and a new tier starts where projected points drop sharply. FLEX ranks RB, WR, and TE
    together by points over replacement for a league of `teams`.

    The week view ranks by start/sit's projection for the week, so injuries, byes, recent form,
    and games already played count. It's empty when the synced data has no weekly projections
    for that week.

    With `playoff_weeks` (1 to 4 weeks, within the regular season), each player also gets
    `playoffs`: their opponent each playoff week (or a bye), graded easy, average, or hard for
    the position from the fantasy points that defense allows, and the whole stretch's rank."""
    if horizon == "ros" and week is not None:
        raise ApiError(422, "invalid_week", "Pass week only with horizon=week.")
    week_points = week_game = None
    if horizon == "week":
        try:
            week = advisor.check_week(week)
        except StartSitError as error:
            raise ApiError(422, error.code, str(error)) from None
        checked = week

        # Not the providers' raw projection, which ignores the injury report: a player who is
        # out or on IR scores 0 and drops off instead of topping the list (#134). Players with
        # no projection for the week stay out, so a week without projections is still empty.
        def week_points(player: Player) -> float | None:
            provider = player.week_projection(checked)
            if provider is None:
                return None
            outlook = advisor.evaluate(player, checked)
            if outlook.status == GameStatus.PLAYED and outlook.actual_points is None:
                return provider  # final, but not collected yet: keep them on the list
            return outlook.projection

        def week_game(player: Player) -> WeekMatchup | None:
            game = advisor.matchups.game(player.team, checked)
            if game is None:
                return None
            return WeekMatchup(game.opponent, game.home, advisor.matchups.environment(player.team, checked))

    result = service.tiers(None if position == "FLEX" else Position(position), teams, week=week, max_players=depth,
                           week_points=week_points, week_game=week_game)
    if playoff_span:
        schedules = playoff_schedules(advisor.matchups, playoff_span)
        result.playoff_weeks = playoff_span
        for tier in result.tiers:
            for row in tier.players:
                row.playoffs = schedules.get(row.position, {}).get(row.team)
    return result

