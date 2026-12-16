"""Importing a league from Sleeper or ESPN: requests, the league as a provider shows it, and
what an import returns."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.data.sources.espn_draft import ESPN_S2_PATTERN, SWID_PATTERN
from app.models.league import League, Provider, UnmatchedPlayer
from app.models.trade import ScoringFormat

# Sleeper league ids are long numbers (18-19 digits); ESPN's are short ones.
SOURCE_LEAGUE_ID_PATTERN = r"^[0-9]{1,20}$"
SOURCE_TEAM_ID_PATTERN = r"^[0-9]{1,20}$"
SLEEPER_USERNAME_PATTERN = r"^[A-Za-z0-9_]{1,40}$"


class ImportSource(BaseModel):
    """A league at a provider. ESPN's private leagues need both cookies; they're sent only to
    ESPN for this request, and never stored."""

    model_config = ConfigDict(extra="forbid")

    provider: Provider
    league_id: str = Field(pattern=SOURCE_LEAGUE_ID_PATTERN, description="The provider's league id")
    season: int | None = Field(default=None, ge=2018, le=2100,
                               description="ESPN only; defaults to the current season. Sleeper ids name a season.")
    espn_s2: str | None = Field(default=None, pattern=ESPN_S2_PATTERN, description="ESPN cookie (private leagues)")
    swid: str | None = Field(default=None, pattern=SWID_PATTERN, description="ESPN cookie (private leagues)")

    @model_validator(mode="after")
    def _cookies(self) -> "ImportSource":
        if (self.espn_s2 is None) != (self.swid is None):
            raise ValueError("Send both espn_s2 and SWID, or neither for a public league.")
        if self.provider != "espn" and self.espn_s2 is not None:
            raise ValueError("Cookies are only for ESPN leagues.")
        return self


class ImportRequest(ImportSource):
    team_id: str = Field(pattern=SOURCE_TEAM_ID_PATTERN, description="Your team, from the preview's teams")


class SleeperLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=SLEEPER_USERNAME_PATTERN)
    season: int | None = Field(default=None, ge=2018, le=2100, description="Defaults to the current season")


# ---------- A league as the provider shows it ----------


class SourcePlayer(BaseModel):
    """A player on a provider's roster, before matching to our pool."""

    provider_id: str
    name: str | None = None
    position: str | None = None
    team: str | None = None
    espn_id: int | None = None  # ESPN's player id, for matching through Player.espn_id


class SourceTeam(BaseModel):
    id: str
    name: str
    owner: str | None = None
    players: list[SourcePlayer]
    waiver_position: int | None = Field(default=None, description="1 = first claim; None if the league uses FAAB")


class SourceLeague(BaseModel):
    provider: Provider
    league_id: str
    season: int
    name: str
    slots: dict[str, int] = Field(description="Our lineup slots (QB, RB, ..., SUPERFLEX); others are left out")
    scoring: ScoringFormat | None = None
    playoff_weeks: tuple[int, int] | None = None
    teams: list[SourceTeam]


# ---------- Responses ----------


class TeamChoice(BaseModel):
    id: str
    name: str
    owner: str | None = None
    players: int = Field(description="How many players are on the team's roster")


class ImportPreview(BaseModel):
    """What importing would bring in, and the teams to choose yours from."""

    provider: Provider
    league_id: str
    season: int
    name: str
    slots: dict[str, int]
    scoring: ScoringFormat | None
    playoff_weeks: tuple[int, int] | None
    teams: list[TeamChoice]


class SleeperLeagueChoice(BaseModel):
    league_id: str
    name: str
    season: int
    teams: int | None = None


class SleeperLeagues(BaseModel):
    username: str
    season: int
    leagues: list[SleeperLeagueChoice]


class LeagueMate(BaseModel):
    """A team in an imported league, read-only, with the players we know of."""

    id: str
    name: str
    owner: str | None = None
    roster: list[str] = Field(description="Our player ids")
    waiver_position: int | None = None
    mine: bool = Field(description="Your team")


class LeagueMates(BaseModel):
    league_id: str
    synced: str | None = Field(description="When the league was last imported; None if it never was")
    teams: list[LeagueMate]


class ImportResult(BaseModel):
    league: League
    unmatched: list[UnmatchedPlayer]
    mates: int = Field(description="How many other teams' rosters were saved")
