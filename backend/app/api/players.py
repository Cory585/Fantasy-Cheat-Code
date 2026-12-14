import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import TypeAdapter

from app.api.dependencies import (
    get_local_player_data,
    get_outlooks,
    get_player_repository,
    get_profile_service,
    get_start_sit_advisor,
    get_stat_tags,
    get_usage_data,
    get_valuation,
)
from app.api.errors import ApiError
from app.api.params import PlayoffWeeks
from app.data.repository import PlayerRepository
from app.models.compare import MAX_COMPARE, MIN_COMPARE, PlayerComparison
from app.models.player import Player, PlayerOutlook, Position
from app.models.profile import PlayerProfile
from app.models.tags import PlayerTag
from app.models.usage import PlayerUsage
from app.services.player_profile import LocalPlayerData, build_profile
from app.services.compare import compare
from app.services.playoffs import DEFAULT_WEEKS, playoff_schedules
from app.services.profiles import ProfileService
from app.services.start_sit import StartSitAdvisor
from app.services.usage import UsageData
from app.services.valuation import ValuationService

router = APIRouter(prefix="/players", tags=["players"])

# App player ids are Sleeper ids (digits) or team abbreviations for defenses; reject anything else
# before it reaches a lookup or a log line.
PLAYER_ID_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"

_PLAYER_LIST = TypeAdapter(list[Player])


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    # Weak comparison: a client may send the tag with or without the W/ prefix.
    return any(tag.strip().removeprefix("W/") == etag.removeprefix("W/") for tag in header.split(","))


@router.get("", response_model=list[Player])
def list_players(
    request: Request,
    position: Position | None = None,
    repo: PlayerRepository = Depends(get_player_repository),
) -> Response:
    """The player pool. Every page loads it, so it carries an ETag: send it back in
    `If-None-Match` and an unchanged pool is a bodiless 304."""
    body = _PLAYER_LIST.dump_json(repo.list(position))
    # Weak, because GZipMiddleware may re-encode the body; the tag describes the content.
    etag = f'W/"{hashlib.sha256(body).hexdigest()[:32]}"'
    # no-cache: the browser keeps a copy but checks it on each use, so a new sync shows up at once.
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


# Declared before /{player_id}, which would otherwise take "compare" as a player id.
@router.get("/compare", response_model=PlayerComparison)
def compare_players(
    ids: Annotated[list[Annotated[str, Query(pattern=PLAYER_ID_PATTERN)]],
                   Query(description=f"{MIN_COMPARE} to {MAX_COMPARE} player ids: ?ids=4984&ids=6794")],
    repo: PlayerRepository = Depends(get_player_repository),
    valuation: ValuationService = Depends(get_valuation),
    usage: UsageData = Depends(get_usage_data),
    outlooks: dict[str, PlayerOutlook] = Depends(get_outlooks),
    stat_tags: tuple[dict[str, list[PlayerTag]], int | None] = Depends(get_stat_tags),
    advisor: StartSitAdvisor = Depends(get_start_sit_advisor),
    playoff_span: PlayoffWeeks = None,
) -> PlayerComparison:
    """Two to four players side by side: rest-of-season projection, points per game (season
    and last 4), usage by week, red-zone touches, remaining schedule, tags, and injury status.
    `leaders` names the best player in each row."""
    unique = list(dict.fromkeys(ids))
    if len(unique) > MAX_COMPARE:
        raise ApiError(422, "too_many_players", f"Compare up to {MAX_COMPARE} players at a time.")
    if len(unique) < MIN_COMPARE:
        raise ApiError(422, "too_few_players", f"Pick at least {MIN_COMPARE} different players to compare.")
    players = []
    for player_id in unique:
        player = repo.get(player_id)
        if player is None:
            raise ApiError(404, "player_not_found", f"Player '{player_id}' not found")
        players.append(player)
    return compare(players, valuation, usage, outlooks, stat_tags[0], advisor.current_week,
                   playoff_schedules(advisor.matchups, playoff_span or DEFAULT_WEEKS))


@router.get("/{player_id}", response_model=Player)
def get_player(player_id: str = Path(pattern=PLAYER_ID_PATTERN), repo: PlayerRepository = Depends(get_player_repository)) -> Player:
    player = repo.get(player_id)
    if player is None:
        raise ApiError(404, "player_not_found", f"Player '{player_id}' not found")
    return player


@router.get("/{player_id}/profile", response_model=PlayerProfile)
def get_player_profile(
    player_id: str = Path(pattern=PLAYER_ID_PATTERN),
    repo: PlayerRepository = Depends(get_player_repository),
    service: ProfileService = Depends(get_profile_service),
    local: LocalPlayerData = Depends(get_local_player_data),
) -> PlayerProfile:
    """Bio, NFL and college stats (from ESPN, cached), and combine results (from nflverse).

    Only players in the app's player pool have profiles. If ESPN can't be reached, the
    profile still returns local data, and `espn.status` / `espn.code` say why ESPN data is
    missing (`upstream_busy` or `upstream_error`, with `retry_after` seconds).
    """
    player = repo.get(player_id)
    if player is None:
        raise ApiError(404, "player_not_found", f"Player '{player_id}' not found")
    return build_profile(player, service, local)


@router.get("/{player_id}/usage", response_model=PlayerUsage)
def get_player_usage(
    player_id: str = Path(pattern=PLAYER_ID_PATTERN),
    repo: PlayerRepository = Depends(get_player_repository),
    usage: UsageData = Depends(get_usage_data),
) -> PlayerUsage:
    """The player's role by week this season: snap share, target and carry share (of the
    team's totals that game), air yards, red-zone work, and points, with missed games and byes
    marked, plus callouts such as rising snaps. `available` is false without collected data,
    and always for kickers and defenses."""
    player = repo.get(player_id)
    if player is None:
        raise ApiError(404, "player_not_found", f"Player '{player_id}' not found")
    return usage.usage(player)
