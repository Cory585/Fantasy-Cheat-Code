"""What every profile-scoped route shares: who's asking, and where their things are stored.

There are no accounts. Each request names its profile with an `X-Profile-Key` header (a random
key the browser makes and keeps; see app/data/league_store.py). Being a custom header, it can't
be sent by another site's form or image tag, and it stays out of URLs and access logs.

Routes that use it: /leagues (app/api/leagues.py), /flags (app/api/flags.py), /searches
(app/api/searches.py), and /waivers (app/api/waivers.py, which only reads). They all live in the same store, `leagues.db`.
"""

import logging
import re
from typing import Annotated

from fastapi import Depends, Header

from app.api.dependencies import get_league_store
from app.api.errors import ApiError
from app.data.league_store import LeagueStore, LeagueStoreError, owner_for
from app.models.league import PROFILE_KEY_PATTERN

log = logging.getLogger(__name__)


def profile_owner(
    x_profile_key: Annotated[str | None, Header(description="The browser's profile key")] = None,
) -> str:
    if not x_profile_key or not re.fullmatch(PROFILE_KEY_PATTERN, x_profile_key):
        raise ApiError(401, "profile_key_required", "Send this browser's profile key in the X-Profile-Key header.")
    return owner_for(x_profile_key)


Owner = Annotated[str, Depends(profile_owner)]
Store = Annotated[LeagueStore, Depends(get_league_store)]


def store_unavailable(error: LeagueStoreError) -> ApiError:
    """The 503 for a store that couldn't be read or written. The cause is logged, never sent."""
    log.error("League store failed: %s", error)
    # The code stays `leagues_unavailable` (clients branch on it); the message fits every route.
    return ApiError(503, "leagues_unavailable",
                    "Your saved data can't be loaded or saved right now. Try again in a moment.")
