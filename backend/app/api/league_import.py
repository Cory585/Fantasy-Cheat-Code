"""Import a league's team from Sleeper or ESPN into a league on the profile.

    POST /leagues/import/sleeper-leagues  a Sleeper user's leagues, to pick one by name
    POST /leagues/import/preview          a provider's league: its settings and teams
    POST /leagues/{league_id}/import      import (or sync again) your team into the league
    GET  /leagues/{league_id}/mates       every team in the league as last imported

Importing replaces the league's roster, lineup spots, and the settings the provider has
(scoring, team count, playoff weeks), and saves every team's roster read-only for waiver
availability and trade partners. Its first import also names the league after the
provider's. Your players we don't have (or past the 40-player limit) are listed in
`unmatched`, never silently dropped; other teams' rosters keep only the players we have.

Every route needs the profile key (`X-Profile-Key`). The browser makes its own key, so this
isn't a login: it keeps other sites from sending these requests (a custom header can't come from
a form or image tag). What limits use of the server as a window onto Sleeper and ESPN is the
per-client rate limit below.

ESPN's private leagues need the `espn_s2` and `SWID` cookies. They're sent to ESPN for that
one request and never stored or logged, so syncing a private league again asks for them
again. Imports are rate limited per client (see app/main.py), like connecting a live draft.

An import is a save: it takes `If-Match` and answers a 409 with the current league, as PUT
/leagues/{id} does (see app/api/leagues.py).
"""

import logging
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.dependencies import get_league_importer, get_player_repository
from app.api.errors import ApiError
from app.api.leagues import LeagueId, conflict_response, expected_version, league_not_found, tag_version
from app.api.profile_key import Owner, Store, store_unavailable
from app.config import settings
from app.data.league_store import LeagueConflict, LeagueStoreError, StoreFull
from app.data.repository import PlayerRepository
from app.models.league import LeagueImport
from app.models.league_import import (
    ImportPreview,
    ImportRequest,
    ImportResult,
    ImportSource,
    LeagueMate,
    LeagueMates,
    SleeperLeagues,
    SleeperLookup,
    SourceLeague,
    TeamChoice,
)
from app.models.trade import MAX_TEAMS
from app.services.league_import import (
    ImportNotFound,
    ImportPrivate,
    ImportUnavailable,
    LeagueImporter,
    PlayerIndex,
    league_name,
    match_players,
)
from app.services.live_draft import default_season

log = logging.getLogger(__name__)

router = APIRouter(prefix="/leagues", tags=["leagues"])

Importer = Annotated[LeagueImporter, Depends(get_league_importer)]
Players = Annotated[PlayerRepository, Depends(get_player_repository)]

PROVIDER_NAMES = {"sleeper": "Sleeper", "espn": "ESPN"}


def _season(season: int | None) -> int:
    return season or default_season(date.today(), settings.live_draft_season_month)


def _read(importer: LeagueImporter, source: ImportSource) -> SourceLeague:
    provider = PROVIDER_NAMES[source.provider]
    try:
        return importer.read(source, _season(source.season))
    except ImportPrivate:
        raise ApiError(403, "espn_private_league",
                       "ESPN says this league is private. Add your espn_s2 and SWID cookies, "
                       "or check that they're current.") from None
    except ImportNotFound:
        where = "for that season" if source.provider == "espn" else ""
        raise ApiError(404, f"{source.provider}_league_not_found",
                       f"{provider} has no league with that id {where}".strip() + ".") from None
    except ImportUnavailable:
        log.warning("League import read failed: %s", source.provider)
        raise ApiError(502, f"{source.provider}_unavailable",
                       f"Couldn't read the league from {provider}. Try again in a moment.") from None


@router.post("/import/sleeper-leagues", response_model=SleeperLeagues)
def sleeper_leagues(body: SleeperLookup, owner: Owner, importer: Importer) -> SleeperLeagues:
    """A Sleeper user's NFL leagues in a season (the current one by default). `owner` is here
    for the profile-key requirement only (see the module docstring)."""
    try:
        return importer.sleeper_leagues(body.username, _season(body.season))
    except ImportNotFound:
        raise ApiError(404, "sleeper_user_not_found", "Sleeper has no user with that name.") from None
    except ImportUnavailable:
        raise ApiError(502, "sleeper_unavailable", "Couldn't read Sleeper. Try again in a moment.") from None


@router.post("/import/preview", response_model=ImportPreview)
def preview_import(body: ImportSource, owner: Owner, importer: Importer) -> ImportPreview:
    """The league's settings and teams, to choose yours from. Nothing is saved."""
    source = _read(importer, body)
    return ImportPreview(
        provider=source.provider, league_id=source.league_id, season=source.season, name=source.name,
        slots=source.slots, scoring=source.scoring, playoff_weeks=source.playoff_weeks,
        teams=[TeamChoice(id=t.id, name=t.name, owner=t.owner, players=len(t.players)) for t in source.teams])


@router.post("/{league_id}/import", response_model=ImportResult,
             responses={409: {"description": "Saved elsewhere since If-Match"}})
def import_league(league_id: LeagueId, body: ImportRequest, owner: Owner, store: Store, importer: Importer,
                  players: Players, response: Response,
                  version: Annotated[int | None, Depends(expected_version)] = None):
    """Import your team (`team_id`, from the preview) into the league, or sync it again."""
    try:
        exists = store.get(owner, league_id) is not None  # checked first: no provider read for a missing league
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    if not exists:
        raise league_not_found()
    source = _read(importer, body)
    mine = next((t for t in source.teams if t.id == body.team_id), None)
    if mine is None:
        raise ApiError(404, "import_team_not_found", "That team isn't in the league. Pick one from its teams.")

    index = PlayerIndex(players.list())  # built once for every team
    roster, unmatched = match_players(mine, index)
    # Your team always, then the others up to the most a league can have.
    kept = [mine] + [t for t in source.teams if t is not mine][:MAX_TEAMS - 1]
    mates = [LeagueMate(id=t.id, name=t.name, owner=t.owner, roster=match_players(t, index)[0],
                        waiver_position=t.waiver_position, mine=t is mine)
             for t in kept]
    # Only what the provider has: the store applies it over the league's settings as they are
    # when the import is saved, not as they were before the provider was read.
    provided = {
        "playoff_weeks": source.playoff_weeks,
        "scoring": source.scoring,
        "teams": len(source.teams) if 2 <= len(source.teams) <= MAX_TEAMS else None,
    }
    settings = {key: value for key, value in provided.items() if value is not None}
    imported = LeagueImport(
        provider=source.provider, league_id=source.league_id, season=source.season, team_id=mine.id,
        team_name=mine.name, league_name=source.name,
        synced=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"), unmatched=unmatched)
    # A league with no lineup spots we know (all IDP, say) keeps its own (None).
    slots = source.slots if any(source.slots.values()) else None
    try:
        league = store.import_league(owner, league_id, league_name(source), slots, roster, settings, imported,
                                     mates, expected_version=version)
    except LeagueConflict as conflict:
        return conflict_response(conflict.current)
    except StoreFull as error:
        raise ApiError(503, "leagues_full", "The server can't hold any more imported leagues right now.") from error
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    if league is None:
        raise league_not_found()  # removed while the provider was being read
    tag_version(league, response)
    return ImportResult(league=league, unmatched=unmatched, mates=sum(1 for m in mates if not m.mine))


@router.get("/{league_id}/mates", response_model=LeagueMates)
def league_mates(league_id: LeagueId, owner: Owner, store: Store) -> LeagueMates:
    """Every team in the league as of its last import, yours first, then by waiver order.
    Empty for a league that was never imported."""
    try:
        league = store.get(owner, league_id)
        if league is None:
            raise league_not_found()
        teams = store.list_mates(owner, league_id)
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    return LeagueMates(league_id=league_id, synced=league.imported.synced if league.imported else None, teams=teams)
