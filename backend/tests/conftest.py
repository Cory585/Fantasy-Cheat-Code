import os

import pytest

# Tests serve stand-in data: at startup (the e2e server runs it), never load the real data or
# refresh it from the providers, whatever the shell exports.
os.environ["WARM_START"] = "0"
os.environ["AUTO_REFRESH_HOURS"] = "0"

from app.api.dependencies import (
    get_adp,
    get_data_source,
    get_defense_breakdowns,
    get_freshness,
    get_injury_reports,
    get_league_importer,
    get_league_store,
    get_live_drafts,
    get_local_player_data,
    get_matchups,
    get_outlooks,
    get_ownership,
    get_player_repository,
    get_profile_service,
    get_stat_tags,
    get_usage_data,
)
from app.data.league_store import LeagueStore
from app.data.ownership import OwnershipTable
from app.data.repository import InMemoryPlayerRepository
from app.data.sample_players import SAMPLE_PLAYERS
from app.main import app, limiter
from app.services.defense_breakdown import DefenseBreakdowns
from app.services.freshness import Freshness
from app.services.injury_report import InjuryReports
from app.services.matchups import MatchupData
from app.services.player_profile import LocalPlayerData
from app.services.usage import UsageData


class NoNetworkLiveDrafts:
    """Default live draft sessions in tests: never contacts ESPN."""

    def __getattr__(self, name):
        raise AssertionError("tests must not read real ESPN drafts; override get_live_drafts")


class NoNetworkImporter:
    """Default league importer in tests: never contacts Sleeper or ESPN."""

    def __getattr__(self, name):
        raise AssertionError("tests must not read real Sleeper or ESPN leagues; override get_league_importer")


class NoNetworkProfiles:
    """Default profile service in tests: never contacts ESPN."""

    def get(self, espn_id):
        raise AssertionError("tests must not fetch real ESPN profiles; override get_profile_service")


@pytest.fixture(autouse=True)
def use_sample_players(tmp_path):
    """Keep tests deterministic regardless of whether a synced player cache exists. Leagues go
    to a fresh database per test, never the real one."""
    leagues = LeagueStore(tmp_path / "leagues.db")
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(SAMPLE_PLAYERS)
    app.dependency_overrides[get_adp] = lambda: {}
    app.dependency_overrides[get_ownership] = lambda: OwnershipTable()
    app.dependency_overrides[get_outlooks] = lambda: {}
    app.dependency_overrides[get_matchups] = lambda: (MatchupData(), {})
    app.dependency_overrides[get_data_source] = lambda: "sample"
    app.dependency_overrides[get_profile_service] = NoNetworkProfiles
    app.dependency_overrides[get_local_player_data] = lambda: LocalPlayerData(None)
    app.dependency_overrides[get_defense_breakdowns] = lambda: DefenseBreakdowns(None)
    app.dependency_overrides[get_league_store] = lambda: leagues
    app.dependency_overrides[get_live_drafts] = NoNetworkLiveDrafts
    app.dependency_overrides[get_league_importer] = NoNetworkImporter
    app.dependency_overrides[get_stat_tags] = lambda: ({}, None)
    app.dependency_overrides[get_injury_reports] = lambda: InjuryReports(None, {}, [])
    app.dependency_overrides[get_freshness] = lambda: Freshness()
    app.dependency_overrides[get_usage_data] = lambda: UsageData(None, None)
    limiter.reset()
    yield
    app.dependency_overrides.clear()
