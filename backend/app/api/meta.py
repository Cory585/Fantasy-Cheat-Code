"""Data freshness: what the API is currently serving."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request

from app.api.dependencies import (
    get_data_source,
    get_freshness,
    get_matchups,
    get_outlooks,
    get_player_repository,
    get_start_sit_advisor,
)
from app.data.repository import PlayerRepository
from app.models.player import PlayerOutlook
from app.services import season as calendar
from app.services.freshness import Freshness
from app.services.matchups import MatchupData
from app.services.start_sit import StartSitAdvisor

router = APIRouter(tags=["meta"])


@router.get("/meta")
def meta(
    request: Request,
    repo: PlayerRepository = Depends(get_player_repository),
    outlooks: dict[str, PlayerOutlook] = Depends(get_outlooks),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
    source: str = Depends(get_data_source),
    data: tuple[MatchupData, dict] = Depends(get_matchups),
    freshness: Freshness = Depends(get_freshness),
) -> dict:
    """Where player data comes from, when it was synced, the weeks it covers, and the current
    week (the first with games still to play, or the calendar week without a collected
    schedule), which start/sit and tiers use by default.

    `source` is what the API is actually serving: "synced" (the sync cache) or "sample" (the
    built-in sample players, used when there's no cache or it couldn't be read). Synced data
    also reports the week it was synced in (`synced_week`) and whether that's before the
    current week (`stale`): rest-of-season totals still drop played weeks, but the providers'
    projections, injuries, and the player pool are from that week.

    `data` says how fresh each collected dataset is: when each was last collected
    (`datasets`), when the newest forecast was made (`weather_at`), and each team's latest
    injury report week, with `stale` when the reports were collected more than two days ago
    during the season. Its lists are empty without a collected database.

    Every page asks for this as it opens, so it's also what starts a background refresh when
    the data is older than REFRESH_ON_OPEN_HOURS. `refreshing` is true while one runs; ask
    again to see when it's done."""
    refresher = getattr(request.app.state, "refresher", None)
    current = advisor.current_week
    info: dict = {
        "source": source, "players": len(repo.list()), "outlooks": len(outlooks),
        "weeks": list(advisor.weeks), "current_week": current,
        "matchups": advisor.matchups.available, "stale": False,
        "refreshing": refresher.opened() if refresher else False,
        "data": freshness.as_meta(now(), _in_season(advisor.matchups), lambda week: _playing(advisor.matchups, week)),
    }
    if source == "synced":
        cache = data[1]
        synced_week = _synced_week(cache, advisor)
        info.update(
            season=cache.get("season"),
            scoring=cache.get("scoring"),
            synced_at=cache.get("synced_at"),
            synced_week=synced_week,
            stale=synced_week < current,
        )
    return info


def now() -> datetime:
    return datetime.now(timezone.utc)


def _in_season(matchups: MatchupData) -> bool:
    """Whether the season is under way: some games played and some still to play (False
    before the first kickoff, after the last game, and without a collected schedule)."""
    games = [game for weeks in matchups.schedule.values() for game in weeks.values()]
    return any(g.played for g in games) and any(not g.played for g in games)


def _playing(matchups: MatchupData, week: int) -> set[str] | None:
    """Teams with a game in a week (None without a collected schedule)."""
    if not matchups.available:
        return None
    return {team for team, weeks in matchups.schedule.items() if week in weeks}


def _synced_week(cache: dict, advisor: StartSitAdvisor) -> int:
    """The week the sync ran in, by the local calendar like the current week, within the weeks
    the cache covers (else the first week it synced)."""
    first, last = advisor.weeks
    synced_on = calendar.local_date(cache.get("synced_at"))
    if synced_on is None or advisor.season is None:
        return first
    return min(max(calendar.week_on(synced_on, advisor.season, advisor.season_start), first), last)
