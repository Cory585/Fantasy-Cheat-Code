"""A league's teams, rosters, and settings from ESPN Fantasy, for importing it.

The same undocumented league endpoint live draft reads (see espn_draft.py), with the views
for rosters (`mRoster`), teams (`mTeam`), and settings (`mSettings`). Private leagues need
the `espn_s2` and `SWID` cookies; they're sent only to ESPN, for this one request, and never
logged or stored.
"""

import re

import httpx

from app.data.sources.espn import API
from app.data.sources.espn_draft import LEAGUE_ID_PATTERN, EspnCredentials, LeagueNotFound, LeaguePrivate
from app.data.sources.http import RateLimitedClient

LEAGUE_VIEWS = ("mRoster", "mTeam", "mSettings")


class EspnLeagueSource:
    def __init__(self, client: RateLimitedClient):
        self._client = client

    def league(self, season: int, league_id: str, credentials: EspnCredentials | None = None) -> dict:
        """ESPN's league JSON. Raises LeaguePrivate (401/403) and LeagueNotFound (400/404, as
        live draft does: ESPN answers 400 for an id too big to be a league)."""
        if not re.fullmatch(LEAGUE_ID_PATTERN, league_id):
            raise LeagueNotFound(league_id)
        headers = {"Cookie": credentials.cookie_header()} if credentials else None
        try:
            data = self._client.get_json(
                f"{API}/seasons/{season}/segments/0/leagues/{league_id}",
                params=[("view", view) for view in LEAGUE_VIEWS],
                headers=headers,
            )
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            if status in (401, 403):
                raise LeaguePrivate(league_id) from None
            if status in (400, 404):
                raise LeagueNotFound(league_id) from None
            raise
        if not isinstance(data, dict):
            raise ValueError("ESPN league response isn't an object")
        return data
