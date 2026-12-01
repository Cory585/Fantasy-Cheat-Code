"""Player finder searches saved on a profile: up to MAX_SEARCHES, each a name, the finder's
filters, and the players that matched when it was saved (so the finder can say what's new).

Like leagues and flags, every request names the profile with the `X-Profile-Key` header (see
app/api/profile_key.py), and searches live in the same store. Saving, renaming, and removing
are rate limited per client (see app/main.py).
"""

from typing import Annotated

from fastapi import APIRouter, Path, Response

from app.api.errors import ApiError
from app.api.profile_key import Owner, Store, store_unavailable
from app.data.league_store import LeagueStoreError, SearchLimitReached, StoreFull
from app.models.searches import MAX_SEARCHES, SEARCH_ID_PATTERN, SavedSearch, SearchInput, SearchList, SearchUpdate

router = APIRouter(prefix="/searches", tags=["leagues"])

SearchId = Annotated[str, Path(pattern=SEARCH_ID_PATTERN)]


def _not_found() -> ApiError:
    return ApiError(404, "search_not_found", "That search isn't saved on this profile.")


@router.get("", response_model=SearchList)
def list_searches(owner: Owner, store: Store) -> SearchList:
    """Every saved search on the profile, oldest first."""
    try:
        return SearchList(searches=store.list_searches(owner))
    except LeagueStoreError as error:
        raise store_unavailable(error) from error


@router.post("", response_model=SavedSearch, status_code=201)
def save_search(body: SearchInput, owner: Owner, store: Store) -> SavedSearch:
    """Save a search. A profile holds at most MAX_SEARCHES (20); past that it's a 409."""
    try:
        return store.create_search(owner, body.name, body.filters, body.players, MAX_SEARCHES)
    except SearchLimitReached as error:
        raise ApiError(409, "search_limit",
                       f"You can save up to {MAX_SEARCHES} searches. Delete one to save another.") from error
    except StoreFull as error:
        raise ApiError(503, "searches_full", "The server can't hold any more saved searches right now.") from error
    except LeagueStoreError as error:
        raise store_unavailable(error) from error


@router.put("/{search_id}", response_model=SavedSearch)
def update_search(search_id: SearchId, body: SearchUpdate, owner: Owner, store: Store) -> SavedSearch:
    """Rename a saved search, and/or replace its filters and players."""
    if (body.filters is None) != (body.players is None):
        raise ApiError(422, "invalid_search", "Send a search's filters and players together.")
    if body.name is None and body.filters is None:
        raise ApiError(422, "invalid_search", "Send a new name, or new filters and players.")
    try:
        search = store.update_search(owner, search_id, name=body.name, filters=body.filters, players=body.players)
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    if search is None:
        raise _not_found()
    return search


@router.delete("/{search_id}", status_code=204)
def delete_search(search_id: SearchId, owner: Owner, store: Store) -> Response:
    try:
        removed = store.delete_search(owner, search_id)
    except LeagueStoreError as error:
        raise store_unavailable(error) from error
    if not removed:
        raise _not_found()
    return Response(status_code=204)
