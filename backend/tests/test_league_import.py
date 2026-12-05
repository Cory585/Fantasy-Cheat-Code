"""League import: parsing recorded Sleeper and ESPN responses, matching players, and reading
the providers (with fake clients: no network)."""

import json
from pathlib import Path

import httpx
import pytest

from app.data.sources.espn_league import EspnLeagueSource
from app.data.sources.sleeper import SleeperSource
from app.models.league_import import ImportSource
from app.models.player import Player, Position
from app.models.trade import ScoringFormat
from app.services.league_import import (
    ImportNotFound,
    ImportPrivate,
    ImportUnavailable,
    LeagueImporter,
    match_players,
    parse_espn,
    parse_sleeper,
)

FIXTURES = Path(__file__).parent / "fixtures" / "league_import"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def sleeper_league():
    return parse_sleeper(fixture("sleeper_league.json"), fixture("sleeper_rosters.json"), fixture("sleeper_users.json"))


PLAYERS = [
    Player(id="qb1", name="Sample QB One", position=Position.QB, team="KC", espn_id=1001),
    Player(id="rb1", name="Sample RB One", position=Position.RB, team="SF", espn_id=3001),
    Player(id="wr1", name="Sample WR One", position=Position.WR, team="MIN"),
    Player(id="dst1", name="Sample Defense", position=Position.DST, team="PIT"),
]


def test_sleeper_league_settings():
    league = sleeper_league()
    assert (league.provider, league.league_id, league.season) == ("sleeper", "1048576000000000000", 2026)
    assert league.name == "Group Chat League"  # spaces tidied
    # BN, IR, and DL (an IDP spot) are left out; SUPER_FLEX is our SUPERFLEX, DEF our DST.
    assert league.slots == {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "SUPERFLEX": 1, "K": 1, "DST": 1}
    assert league.scoring == ScoringFormat.HALF_PPR
    # 4 playoff teams = 2 rounds, plus a two-week final (round type 1): weeks 15-17.
    assert league.playoff_weeks == (15, 17)


def test_sleeper_teams_owners_and_waivers():
    teams = sleeper_league().teams
    assert [t.id for t in teams] == ["1", "2", "3", "4"]
    one, two, empty, kicker = teams
    assert (one.name, one.owner, one.waiver_position) == ("Touchdown Town", "alex", 1)
    assert [p.provider_id for p in one.players] == ["rb1", "rb2", "te1"]  # the repeat is dropped
    assert (two.name, two.owner) == ("sam", "sam")  # no team name: the owner's
    assert [(p.provider_id, p.position, p.team) for p in two.players if p.position] == [("PIT", "DST", "PIT")]
    assert (empty.name, empty.owner, empty.players) == ("Team 3", None, [])
    assert kicker.waiver_position is None


def test_sleeper_faab_leagues_have_no_waiver_order():
    raw = fixture("sleeper_league.json")
    raw["settings"]["waiver_type"] = 2
    league = parse_sleeper(raw, fixture("sleeper_rosters.json"), fixture("sleeper_users.json"))
    assert all(t.waiver_position is None for t in league.teams)


def test_playoffs_that_dont_fit_are_left_out():
    raw = fixture("sleeper_league.json")
    raw["settings"].update(playoff_week_start=17, playoff_teams=8)  # 3 rounds from week 17: past week 18
    assert parse_sleeper(raw, [], []).playoff_weeks is None


def test_espn_league_settings_and_teams():
    league = parse_espn(fixture("espn_league.json"), "777", 2026)
    assert (league.provider, league.name, league.season) == ("espn", "Office League", 2026)
    # The RB/WR spot (3) is a FLEX too; OP (7) has none; bench and IR are left out.
    assert league.slots == {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 2, "SUPERFLEX": 0, "K": 1, "DST": 1}
    assert league.scoring == ScoringFormat.PPR
    assert league.playoff_weeks == (15, 17)  # 14 regular-season weeks, 6 teams = 3 rounds
    one, two = league.teams
    assert (one.id, one.name, one.owner, one.waiver_position) == ("1", "Team One", "office_alex", 2)
    assert (two.name, two.owner) == ("Second Place", "office_sam")
    assert [(p.espn_id, p.position, p.team) for p in one.players] == [
        (1001, "QB", "KC"), (-16023, "DST", "PIT"), (4242, "WR", "WAS")]


def test_matching_by_id_espn_id_and_defense_team():
    league = sleeper_league()
    ids, unmatched = match_players(league.teams[1], PLAYERS)  # qb1, wr1, PIT, 9999
    assert ids == ["qb1", "wr1", "dst1"]
    assert [(u.provider_id, u.name) for u in unmatched] == [("9999", None)]

    espn = parse_espn(fixture("espn_league.json"), "777", 2026)
    ids, unmatched = match_players(espn.teams[0], PLAYERS)
    assert ids == ["qb1", "dst1"]  # the defense by its team; ESPN's id for it isn't ours
    assert [(u.name, u.position, u.team) for u in unmatched] == [("Rookie Nobody", "WR", "WAS")]


class FakeClient:
    """Answers get_json from a dict of URL suffix -> response (or exception)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get_json(self, url, params=None, headers=None):
        self.calls.append((url, params, headers))
        for suffix, answer in self.routes.items():
            if url.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise AssertionError(f"unexpected {url}")


def status_error(code):
    request = httpx.Request("GET", "https://example.test")
    return httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, request=request))


def importer(sleeper_routes=None, espn_routes=None):
    sleeper, espn = FakeClient(sleeper_routes or {}), FakeClient(espn_routes or {})
    return LeagueImporter(SleeperSource(sleeper), EspnLeagueSource(espn)), sleeper, espn


SLEEPER_ID = "1048576000000000000"


def sleeper_routes():
    return {f"/league/{SLEEPER_ID}": fixture("sleeper_league.json"),
            f"/league/{SLEEPER_ID}/rosters": fixture("sleeper_rosters.json"),
            f"/league/{SLEEPER_ID}/users": fixture("sleeper_users.json")}


def test_reads_a_sleeper_league():
    reader, _, _ = importer(sleeper_routes())
    league = reader.read(ImportSource(provider="sleeper", league_id=SLEEPER_ID), 2026)
    assert league.name == "Group Chat League" and len(league.teams) == 4


def test_sleeper_errors():
    missing, _, _ = importer({f"/league/{SLEEPER_ID}": None})  # Sleeper answers null for no league
    with pytest.raises(ImportNotFound):
        missing.read(ImportSource(provider="sleeper", league_id=SLEEPER_ID), 2026)
    down, _, _ = importer({f"/league/{SLEEPER_ID}": status_error(503)})
    with pytest.raises(ImportUnavailable):
        down.read(ImportSource(provider="sleeper", league_id=SLEEPER_ID), 2026)
    odd, _, _ = importer({**sleeper_routes(), f"/league/{SLEEPER_ID}": {"name": "No season"}})
    with pytest.raises(ImportUnavailable):
        odd.read(ImportSource(provider="sleeper", league_id=SLEEPER_ID), 2026)


SWID = "{ABCDEF12-3456-7890-ABCD-EF1234567890}"


def test_reads_an_espn_league_with_cookies_sent_only_as_a_header():
    reader, _, espn = importer(espn_routes={"/leagues/777": fixture("espn_league.json")})
    source = ImportSource(provider="espn", league_id="777", espn_s2="a" * 40, swid=SWID)
    league = reader.read(source, 2026)
    assert league.name == "Office League"
    url, params, headers = espn.calls[0]
    assert "/seasons/2026/" in url and ("view", "mRoster") in params
    assert headers["Cookie"].startswith("espn_s2=" + "a" * 40)


@pytest.mark.parametrize(("code", "error"), [(401, ImportPrivate), (403, ImportPrivate), (404, ImportNotFound),
                                             (400, ImportNotFound), (500, ImportUnavailable)])
def test_espn_errors(code, error):
    reader, _, _ = importer(espn_routes={"/leagues/777": status_error(code)})
    with pytest.raises(error):
        reader.read(ImportSource(provider="espn", league_id="777"), 2026)


def test_espn_league_ids_too_long_for_espn_are_not_found():
    reader, _, espn = importer()
    with pytest.raises(ImportNotFound):
        reader.read(ImportSource(provider="espn", league_id="1" * 15), 2026)
    assert espn.calls == []


def test_cookies_are_only_for_espn():
    with pytest.raises(ValueError, match="only for ESPN"):
        ImportSource(provider="sleeper", league_id="1", espn_s2="a" * 40, swid=SWID)
    with pytest.raises(ValueError, match="both"):
        ImportSource(provider="espn", league_id="1", espn_s2="a" * 40)


def test_sleeper_user_leagues():
    reader, _, _ = importer({"/user/alex": {"user_id": "111"},
                             "/user/111/leagues/nfl/2026": [
                                 {"league_id": SLEEPER_ID, "name": "Group Chat", "season": "2026", "total_rosters": 4},
                                 {"league_id": None, "name": "Broken"}]})
    result = reader.sleeper_leagues("alex", 2026)
    assert [(c.league_id, c.name, c.teams) for c in result.leagues] == [(SLEEPER_ID, "Group Chat", 4)]
    nobody, _, _ = importer({"/user/ghost": None})
    with pytest.raises(ImportNotFound):
        nobody.sleeper_leagues("ghost", 2026)
