"""Flagged players on a profile: waiver targets to keep an eye on, up to MAX_FLAGS.

Like leagues, every request names the profile with the `X-Profile-Key` header (see
app/api/profile_key.py), and flags live in the same store. Flagging is idempotent: flagging a
player twice keeps the first time, and removing one that isn't flagged is a 404.

A flag can carry a short private note (`PUT` with `{"note": "..."}`). Notes are stored and sent
as plain text; the pages always insert them as text, never as HTML. Unflagging deletes the note.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Response

from app.api.errors import ApiError
from app.api.profile_key import Owner, Store, store_unavailable
from app.data.league_store import FlagLimitReached, LeagueStoreError, StoreFull
from app.models.flags import MAX_FLAGS, FlagInput, FlagList
from app.models.league import PlayerId

router = APIRouter(prefix="/flags", tags=["leagues"])

FlagId = Annotated[PlayerId, Path(description="The player's id, as in /players")]


@router.get("", response_model=FlagList)
def list_flags(owner: Owner, store: Store) -> FlagList:
    """Every flagged player on the profile, most recently flagged first."""
    try:
        return FlagList(flags=store.list_flags(owner))
    except LeagueStoreError as error:
        raise store_unavailable(error) from error


@router.put("/{player_id}", response_model=FlagList)
def add_flag(player_id: FlagId, owner: Owner, store: Store, body: FlagInput | None = None) -> FlagList:
    """Flag a player, and with a body, set (or clear) their note. A profile holds at most
    MAX_FLAGS (100); past that it's a 409."""
    set_note = body is not None and "note" in body.model_fields_set
    try:
        return FlagList(flags=store.add_flag(owner, player_id, MAX_FLAGS,
                                             note=body.note if set_note else None, set_note=set_note))
    except FlagLimitReached as error:
        raise ApiError(409, "flag_limit",
                       f"You can flag up to {MAX_FLAGS} players. Unflag one to add another.") from error
    except StoreFull as error:
        raise ApiError(503, "flags_full", "The server can't hold any more flagged players right now.") from error
    except LeagueStoreError as error:
        raise store_unavailable(error) from error


@router.delete("/{player_id}", status_code=204)
def remove_flag(player_id: FlagId, owner: Owner, store: Store) -> Response:
    try:
        removed = store.remove_flag(owner, player_id)
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    if not removed:
        raise ApiError(404, "flag_not_found", "That player isn't flagged on this profile.")
    return Response(status_code=204)
