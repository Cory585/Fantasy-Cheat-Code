"""Waiver wire pickups for a profile, and a drop for one of its leagues (see app/services/waivers.py)."""

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import (
    get_injury_reports,
    get_outlooks,
    get_ownership,
    get_player_repository,
    get_start_sit_advisor,
    get_stat_tags,
    get_valuation,
)
from app.api.errors import ApiError
from app.api.profile_key import Owner, Store, store_unavailable
from app.data.league_store import LeagueStoreError
from app.data.ownership import OwnershipTable
from app.data.repository import PlayerRepository
from app.models.league import LEAGUE_ID_PATTERN
from app.models.league_import import LeagueMate
from app.models.player import PlayerOutlook, Position
from app.models.start_sit import LineupSlot
from app.models.tags import PlayerTag
from app.models.trade import LeagueSettings
from app.models.waivers import WaiverOrder, WaiverReport
from app.services.injury_report import InjuryReports
from app.services.playoffs import DEFAULT_WEEKS, playoff_schedules
from app.services.start_sit import StartSitAdvisor
from app.services.tags import player_tags
from app.services.valuation import ValuationService
from app.services.waiver_claims import teams_ahead
from app.services.waivers import MAX_CANDIDATES, WaiverService

router = APIRouter(prefix="/waivers", tags=["leagues"])

WaiverPosition = Literal["QB", "RB", "WR", "TE", "K", "DST"]

DEFAULT_TEAMS = 12
# Without an import only your own rosters are known, so players on other teams can't be left out.
AVAILABILITY_WARNING = ("Availability isn't checked against the other teams in your league, so some of "
                        "these players may already be owned. Import the league on My team to check it.")
NO_ORDER_WARNING = ("This league has no waiver order (it may use a FAAB budget), so the chance of a claim "
                    "going through isn't estimated.")


@router.get("", response_model=WaiverReport)
def waivers(
    owner: Owner,
    store: Store,
    horizon: Literal["ros", "week"] = Query("ros", description="Rest of season, or this week"),
    position: WaiverPosition | None = Query(None, description="Default: every position"),
    league: str | None = Query(None, pattern=LEAGUE_ID_PATTERN, description="Suggest a drop from this league"),
    teams: int | None = Query(None, ge=4, le=20, description="League size, for replacement levels. "
                              "Default: the chosen league's (as imported), else 12"),
    limit: int = Query(MAX_CANDIDATES, ge=1, le=MAX_CANDIDATES),
    repo: PlayerRepository = Depends(get_player_repository),
    valuation: ValuationService = Depends(get_valuation),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
    outlooks: dict[str, PlayerOutlook] = Depends(get_outlooks),
    stat_tags: tuple[dict[str, list[PlayerTag]], int | None] = Depends(get_stat_tags),
    injuries: InjuryReports = Depends(get_injury_reports),
    ownership: OwnershipTable = Depends(get_ownership),
) -> WaiverReport:
    """The best pickups among players on none of this profile's league rosters, each with a
    pickup score, tier, and reasons, and (with `league`) the bench player to drop for them. An
    imported league with a waiver order also gives each the chance your claim goes through."""
    try:
        leagues = store.list(owner)
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    chosen = None
    if league is not None:
        chosen = next((x for x in leagues if x.id == league), None)
        if chosen is None:
            raise ApiError(404, "league_not_found", "That league isn't on this profile.")
    # With a league chosen, only its roster is off the wire: a player on your team in another
    # league is still a pickup here. Without one, every roster of the profile is left out.
    rostered = set(chosen.roster) if chosen else {player_id for x in leagues for player_id in x.roster}
    imported_teams = []
    if chosen is not None and chosen.imported is not None:
        # An imported league saved every team's roster: those players are owned, not available.
        try:
            imported_teams = store.list_mates(owner, chosen.id)
        except LeagueStoreError as error:
            raise store_unavailable(error) from error
        rostered |= {player_id for team in imported_teams for player_id in team.roster}
    teams = teams or (chosen.settings.teams if chosen else None) or DEFAULT_TEAMS

    players = repo.list()
    week = advisor.current_week
    playoffs = playoff_schedules(advisor.matchups, chosen.settings.playoff_weeks if chosen else DEFAULT_WEEKS)

    def tags(player):  # only the scored pool needs them, so they're built on demand
        return player_tags(player, stat_tags[0], outlooks.get(player.id), week, playoffs)

    settings = LeagueSettings(num_teams=teams, roster_slots=chosen.slots if chosen else LeagueSettings().roster_slots)
    service = WaiverService(players, valuation, advisor, tags, outlooks, injuries.week(injuries.latest_week()),
                            ownership)
    ahead = teams_ahead(imported_teams)
    candidates = service.candidates(rostered, settings, horizon, Position(position) if position else None, limit,
                                    ahead)

    drop, warnings = None, []
    if chosen is not None:
        roster = repo.get_many(chosen.roster)
        slots = {LineupSlot(slot): count for slot, count in chosen.slots.items()}
        drop = service.drop(roster, slots)
        if not roster:
            warnings.append("This league's roster is empty, so there's no one to drop.")
        elif drop is None:
            warnings.append("No drop to suggest: every bench player is needed to field a full lineup in a bye "
                            "week, or there's no bench.")
    if not imported_teams:
        warnings.append(AVAILABILITY_WARNING)
    elif ahead is None:
        warnings.append(NO_ORDER_WARNING)
    if not advisor.matchups.available:
        warnings.append("No collected stats yet: ranked on projections only, without openings or usage trends.")
    return WaiverReport(horizon=horizon, week=week, position=position, teams=teams,
                        league_id=chosen.id if chosen else None, excluded=len(rostered),
                        synced=chosen.imported.synced if chosen and chosen.imported else None,
                        waiver_order=_order(imported_teams) if ahead is not None else None, candidates=candidates,
                        drop=drop, warnings=warnings)


def _order(teams: list[LeagueMate]) -> WaiverOrder:
    mine = next(t for t in teams if t.mine)
    return WaiverOrder(position=mine.waiver_position, teams=len(teams))
