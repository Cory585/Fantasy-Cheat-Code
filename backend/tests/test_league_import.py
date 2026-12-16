"""League import: parsing recorded Sleeper and ESPN responses, matching players, and reading
the providers (with fake clients: no network)."""

import json
import secrets
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_league_importer, get_league_store, get_player_repository
from app.data.league_store import LeagueStore
from app.data.repository import InMemoryPlayerRepository
from app.data.sources.espn_league import EspnLeagueSource
from app.data.sources.sleeper import SleeperSource
from app.main import app
from app.models.league_import import ImportSource, SourcePlayer, SourceTeam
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

client = TestClient(app)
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


# ---------- API ----------


def use(reader, players=PLAYERS):
    app.dependency_overrides[get_league_importer] = lambda: reader
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(players)


def new_league(headers, **extra):
    return client.post("/leagues", headers=headers, json={"name": "Mine", "roster": ["wr1"], **extra}).json()


def headers():
    return {"X-Profile-Key": secrets.token_urlsafe(32)}


def test_preview_lists_the_teams_to_choose_from():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    resp = client.post("/leagues/import/preview", headers=headers(), json={"provider": "sleeper", "league_id": SLEEPER_ID})
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Group Chat League" and body["scoring"] == "half_ppr"
    assert [(t["id"], t["name"], t["players"]) for t in body["teams"]][:2] == [("1", "Touchdown Town", 3),
                                                                              ("2", "sam", 4)]


def test_import_fills_the_league_and_saves_every_team():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    league = new_league(h)
    resp = client.post(f"/leagues/{league['id']}/import", headers={**h, "If-Match": '"1"'},
                       json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "2"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    saved = body["league"]
    assert saved["id"] == league["id"] and saved["version"] == 2 and resp.headers["ETag"] == '"2"'
    assert saved["roster"] == ["qb1", "wr1", "dst1"]
    assert saved["name"] == "Group Chat League"
    assert saved["slots"]["SUPERFLEX"] == 1
    assert saved["settings"] == {"playoff_weeks": [15, 17], "scoring": "half_ppr", "teams": 4}
    imported = saved["imported"]
    assert (imported["provider"], imported["team_id"], imported["team_name"]) == ("sleeper", "2", "sam")
    assert [u["provider_id"] for u in body["unmatched"]] == ["9999"] == [u["provider_id"] for u in imported["unmatched"]]
    assert body["mates"] == 3

    mates = client.get(f"/leagues/{league['id']}/mates", headers=h).json()
    assert mates["synced"] == imported["synced"]
    assert [(t["name"], t["mine"]) for t in mates["teams"]][0] == ("sam", True)
    alex = next(t for t in mates["teams"] if t["name"] == "Touchdown Town")
    assert alex["roster"] == ["rb1"] and alex["waiver_position"] == 1  # rb2 and te1 aren't in this pool

    # It's in the league list too, and a plain save keeps it.
    put = client.put(f"/leagues/{league['id']}", headers=h, json={"name": "Renamed", "roster": ["qb1"]}).json()
    assert put["imported"]["team_id"] == "2" and put["settings"]["scoring"] == "half_ppr"


def test_syncing_again_keeps_a_rename_and_checks_the_version():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    league = new_league(h)
    source = {"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "2"}
    client.post(f"/leagues/{league['id']}/import", headers=h, json=source)
    client.put(f"/leagues/{league['id']}", headers=h, json={"name": "Renamed", "roster": []})
    stale = client.post(f"/leagues/{league['id']}/import", headers={**h, "If-Match": '"2"'}, json=source)
    assert stale.status_code == 409 and stale.json()["code"] == "league_conflict"
    assert stale.json()["league"]["version"] == 3
    again = client.post(f"/leagues/{league['id']}/import", headers={**h, "If-Match": '"3"'}, json=source).json()
    assert again["league"]["name"] == "Renamed" and again["league"]["roster"] == ["qb1", "wr1", "dst1"]
    assert again["league"]["version"] == 4


def test_an_espn_import_matches_by_espn_id():
    reader, _, _ = importer(espn_routes={"/leagues/777": fixture("espn_league.json")})
    use(reader)
    h = headers()
    league = new_league(h)
    body = client.post(f"/leagues/{league['id']}/import", headers=h,
                       json={"provider": "espn", "league_id": "777", "season": 2026, "team_id": "1"}).json()
    assert body["league"]["roster"] == ["qb1", "dst1"]
    assert body["league"]["settings"]["scoring"] == "ppr"
    assert [u["name"] for u in body["unmatched"]] == ["Rookie Nobody"]


def test_import_errors():
    h = headers()
    league = new_league(h)
    url = f"/leagues/{league['id']}/import"
    private, _, _ = importer(espn_routes={"/leagues/777": status_error(401)})
    use(private)
    resp = client.post(url, headers=h, json={"provider": "espn", "league_id": "777", "team_id": "1"})
    assert resp.status_code == 403 and resp.json()["code"] == "espn_private_league"
    assert "espn_s2" in resp.json()["detail"]

    missing, _, _ = importer({f"/league/{SLEEPER_ID}": None})
    use(missing)
    resp = client.post(url, headers=h, json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"})
    assert resp.status_code == 404 and resp.json()["code"] == "sleeper_league_not_found"

    down, _, _ = importer({f"/league/{SLEEPER_ID}": status_error(500)})
    use(down)
    resp = client.post("/leagues/import/preview", headers=h, json={"provider": "sleeper", "league_id": SLEEPER_ID})
    assert resp.status_code == 502 and resp.json()["code"] == "sleeper_unavailable"

    reader, _, _ = importer(sleeper_routes())
    use(reader)
    resp = client.post(url, headers=h, json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "99"})
    assert resp.status_code == 404 and resp.json()["code"] == "import_team_not_found"
    assert client.get(f"/leagues/{league['id']}", headers=h).json()["version"] == 1  # nothing saved

    other = client.post("/leagues/nosuchleague1/import", headers=h,
                        json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"})
    assert other.status_code == 404 and other.json()["code"] == "league_not_found"
    assert client.post(url, json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"}).status_code == 401
    bad = client.post(url, headers=h, json={"provider": "yahoo", "league_id": "1", "team_id": "1"})
    assert bad.status_code == 422


def test_removing_a_league_removes_its_teams():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    league = new_league(h)
    client.post(f"/leagues/{league['id']}/import", headers=h,
                json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"})
    assert client.delete(f"/leagues/{league['id']}", headers=h).status_code == 204
    assert client.get(f"/leagues/{league['id']}/mates", headers=h).status_code == 404
    # Another profile can't read them either.
    league = new_league(h)
    client.post(f"/leagues/{league['id']}/import", headers=h,
                json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"})
    assert client.get(f"/leagues/{league['id']}/mates", headers=headers()).status_code == 404


def test_a_league_never_imported_has_no_mates():
    h = headers()
    league = new_league(h)
    assert client.get(f"/leagues/{league['id']}/mates", headers=h).json() == {
        "league_id": league["id"], "synced": None, "teams": []}


def test_sleeper_user_lookup_endpoint():
    reader, _, _ = importer({"/user/alex": {"user_id": "111"},
                             "/user/111/leagues/nfl/2026": [{"league_id": SLEEPER_ID, "name": "Group Chat"}]})
    use(reader)
    body = client.post("/leagues/import/sleeper-leagues", headers=headers(), json={"username": "alex", "season": 2026}).json()
    assert body["leagues"][0]["league_id"] == SLEEPER_ID
    nobody, _, _ = importer({"/user/ghost": None})
    use(nobody)
    resp = client.post("/leagues/import/sleeper-leagues", headers=headers(), json={"username": "ghost", "season": 2026})
    assert resp.status_code == 404 and resp.json()["code"] == "sleeper_user_not_found"
    assert client.post("/leagues/import/sleeper-leagues", headers=headers(), json={"username": "../etc"}).status_code == 422


def test_imports_are_rate_limited():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    codes = [client.post("/leagues/import/preview", headers=h, json={"provider": "sleeper", "league_id": SLEEPER_ID}).status_code
             for _ in range(10)]
    assert codes[:8] == [200] * 8 and 429 in codes


def test_reading_a_provider_needs_a_profile_key():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    resp = client.post("/leagues/import/preview", json={"provider": "sleeper", "league_id": SLEEPER_ID})
    assert resp.status_code == 401 and resp.json()["code"] == "profile_key_required"
    assert client.post("/leagues/import/sleeper-leagues", json={"username": "alex"}).status_code == 401


# ---------- Review follow-ups ----------


def test_missing_receptions_scoring_means_standard():
    raw = fixture("sleeper_league.json")
    del raw["scoring_settings"]["rec"]
    assert parse_sleeper(raw, [], []).scoring == ScoringFormat.STANDARD
    raw["scoring_settings"] = {}
    assert parse_sleeper(raw, [], []).scoring is None  # no scoring at all: unknown
    espn = fixture("espn_league.json")
    espn["settings"]["scoringSettings"]["scoringItems"] = [{"statId": 4, "points": 4.0}]
    assert parse_espn(espn, "777", 2026).scoring == ScoringFormat.STANDARD


@pytest.mark.parametrize(("round_type", "weeks"), [(0, (15, 16)), (1, (15, 17)), (2, (15, 18))])
def test_sleeper_playoff_round_types(round_type, weeks):
    raw = fixture("sleeper_league.json")
    raw["settings"]["playoff_round_type"] = round_type  # 4 teams: 2 rounds
    assert parse_sleeper(raw, [], []).playoff_weeks == weeks


def test_espn_playoffs_follow_matchup_periods():
    raw = fixture("espn_league.json")
    schedule = raw["settings"]["scheduleSettings"]
    schedule.update(playoffTeamCount=4, playoffMatchupPeriodLength=2)
    assert parse_espn(raw, "777", 2026).playoff_weeks == (15, 18)  # 2 rounds of 2 weeks
    # Two-week matchups from week 1: the 8th matchup period (the first round) is weeks 15-16.
    schedule.update(matchupPeriodCount=7, matchupPeriods={str(p): [2 * p - 1, 2 * p] for p in range(1, 10)})
    assert parse_espn(raw, "777", 2026).playoff_weeks == (15, 18)


def test_espn_flex_and_superflex_slots():
    raw = fixture("espn_league.json")
    raw["settings"]["rosterSettings"]["lineupSlotCounts"] = {"0": 1, "3": 1, "5": 1, "7": 1, "23": 1}
    slots = parse_espn(raw, "777", 2026).slots
    assert (slots["FLEX"], slots["SUPERFLEX"], slots["QB"]) == (3, 1, 1)


def test_espn_faab_leagues_have_no_waiver_order():
    raw = fixture("espn_league.json")
    raw["settings"]["acquisitionSettings"] = {"isUsingAcquisitionBudget": True}
    assert all(t.waiver_position is None for t in parse_espn(raw, "777", 2026).teams)


def test_other_sports_are_not_found():
    raw = fixture("sleeper_league.json")
    raw["sport"] = "nba"
    with pytest.raises(ImportNotFound):
        parse_sleeper(raw, [], [])


def test_players_past_the_roster_limit_are_reported():
    pool = [Player(id=f"p{i}", name=f"P {i}", position=Position.WR, team="KC") for i in range(42)]
    team = SourceTeam(id="1", name="Deep", players=[SourcePlayer(provider_id=p.id) for p in pool])
    ids, left = match_players(team, pool)
    assert len(ids) == 40
    assert [(u.provider_id, u.name, u.reason) for u in left] == [("p40", "P 40", "roster_full"),
                                                                  ("p41", "P 41", "roster_full")]


def test_your_team_is_kept_in_a_league_of_more_than_32_teams():
    rosters = [{"roster_id": i, "owner_id": None, "players": []} for i in range(1, 36)]
    rosters[-1]["players"] = ["qb1"]
    routes = {**sleeper_routes(), f"/league/{SLEEPER_ID}/rosters": rosters, f"/league/{SLEEPER_ID}/users": []}
    reader, _, _ = importer(routes)
    use(reader)
    h = headers()
    league = new_league(h)
    body = client.post(f"/leagues/{league['id']}/import", headers=h,
                       json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "35"}).json()
    assert body["league"]["roster"] == ["qb1"] and body["mates"] == 31
    teams = client.get(f"/leagues/{league['id']}/mates", headers=h).json()["teams"]
    assert len(teams) == 32 and teams[0]["id"] == "35" and teams[0]["mine"]


def test_espn_cookies_are_never_stored_or_logged(tmp_path, caplog):
    store = LeagueStore(tmp_path / "cookies.db")
    app.dependency_overrides[get_league_store] = lambda: store
    s2 = "SECRETS2" + "x" * 40
    reader, _, espn = importer(espn_routes={"/leagues/777": fixture("espn_league.json")})
    use(reader)
    h = headers()
    league = new_league(h)
    source = {"provider": "espn", "league_id": "777", "team_id": "1", "espn_s2": s2, "swid": SWID}
    assert client.post(f"/leagues/{league['id']}/import", headers=h, json=source).status_code == 200
    espn.routes["/leagues/777"] = status_error(500)
    with caplog.at_level("DEBUG"):
        assert client.post(f"/leagues/{league['id']}/import", headers=h, json=source).status_code == 502
    assert s2 not in caplog.text and "ABCDEF12" not in caplog.text
    for path in tmp_path.glob("cookies.db*"):
        data = path.read_bytes()
        assert s2.encode() not in data and b"ABCDEF12" not in data


def test_another_profile_cant_import_into_or_read_a_league():
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    league = new_league(h)
    source = {"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"}
    client.post(f"/leagues/{league['id']}/import", headers=h, json=source)
    other = headers()
    resp = client.post(f"/leagues/{league['id']}/import", headers=other, json={**source, "team_id": "2"})
    assert resp.status_code == 404 and resp.json()["code"] == "league_not_found"
    assert client.get(f"/leagues/{league['id']}/mates", headers=other).status_code == 404
    mine = client.get(f"/leagues/{league['id']}/mates", headers=h).json()["teams"]
    assert mine[0]["id"] == "1" and mine[0]["mine"]


def saved_import(**extra):
    from app.models.league import LeagueImport

    return LeagueImport(provider="sleeper", league_id="1", season=2026, team_id="1", team_name="Me",
                        league_name="Their league", synced="2026-01-01T00:00:00Z", **extra)


def mate(team_id, mine=False):
    from app.models.league_import import LeagueMate

    return LeagueMate(id=team_id, name=f"Team {team_id}", roster=["qb1"], mine=mine)


def test_an_import_leaves_alone_what_the_provider_doesnt_have_as_the_league_is_when_saved(tmp_path):
    """The provider is read before the import is saved; a save made meanwhile must survive it."""
    from app.models.league import LeagueSettings

    store = LeagueStore(tmp_path / "merge.db")
    league = store.create("owner", "Mine", {"WR": 3}, ["wr1"], limit=10)
    # Another tab saves new playoff weeks while the provider is still being read.
    store.update("owner", league.id, "Mine", {"WR": 3}, ["wr1"], settings=LeagueSettings(playoff_weeks=(14, 16)))
    saved = store.import_league("owner", league.id, "Their league", None, ["qb1"], {"scoring": "ppr", "teams": 10},
                                saved_import(), [mate("1", mine=True)])
    assert saved.settings.playoff_weeks == (14, 16)  # not undone
    assert (saved.settings.scoring, saved.settings.teams) == (ScoringFormat.PPR, 10)
    assert saved.slots["WR"] == 3 and saved.roster == ["qb1"]  # slots=None keeps the league's spots
    assert saved.name == "Their league"  # the first import names it...
    store.update("owner", league.id, "Renamed", saved.slots, saved.roster)
    again = store.import_league("owner", league.id, "Their league", {"QB": 1}, ["qb1"], {}, saved_import(), [])
    assert again.name == "Renamed" and again.slots["QB"] == 1  # ...and a rename sticks


def test_saved_teams_are_capped_across_profiles(tmp_path):
    from app.data.league_store import StoreFull

    store = LeagueStore(tmp_path / "cap.db", max_mates_total=3)
    first = store.create("a", "One", {}, [], limit=10)
    second = store.create("b", "Two", {}, [], limit=10)
    store.import_league("a", first.id, "One", None, [], {}, saved_import(), [mate("1"), mate("2")])
    with pytest.raises(StoreFull):
        store.import_league("b", second.id, "Two", None, [], {}, saved_import(), [mate("1"), mate("2")])
    assert store.get("b", second.id).imported is None and store.list_mates("b", second.id) == []
    # Syncing the first league again replaces its teams, so it doesn't count against itself.
    store.import_league("a", first.id, "One", None, [], {}, saved_import(), [mate("1"), mate("2"), mate("3")])
    assert len(store.list_mates("a", first.id)) == 3


def test_a_full_store_answers_503_not_a_half_import(tmp_path):
    store = LeagueStore(tmp_path / "full.db", max_mates_total=1)
    app.dependency_overrides[get_league_store] = lambda: store
    reader, _, _ = importer(sleeper_routes())
    use(reader)
    h = headers()
    league = new_league(h)
    resp = client.post(f"/leagues/{league['id']}/import", headers=h,
                       json={"provider": "sleeper", "league_id": SLEEPER_ID, "team_id": "1"})
    assert resp.status_code == 503 and resp.json()["code"] == "leagues_full"
    assert client.get(f"/leagues/{league['id']}", headers=h).json()["imported"] is None
