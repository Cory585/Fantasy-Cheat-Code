"""Fantasy playoff schedules: grades, ranks, byes, tags, and the routes that show them."""

from fastapi.testclient import TestClient

from app.api.dependencies import get_matchups
from app.main import app
from app.models.player import Player, Position
from app.models.playoffs import Grade
from app.services.matchups import Game, MatchupData
from app.services.playoffs import playoff_schedules, playoff_tag
from app.services.special_teams import ModelEstimate, TeamModels
from app.services.tags import status_tags

client = TestClient(app)

# 12 teams, named by how generous their defense is to WRs: D00 allows the most.
TEAMS = [f"D{i:02d}" for i in range(12)]
FACTORS = {pos: {team: round(1.3 - 0.05 * i, 2) for i, team in enumerate(TEAMS)} for pos in Position}


def schedule(**special):
    """Every team plays one opponent in weeks 15-17 (D00 vs D11, D01 vs D10, ...), plus overrides."""
    games = {team: {} for team in TEAMS}
    for week in (15, 16, 17):
        for i in range(6):
            a, b = TEAMS[i], TEAMS[11 - i]
            games[a][week] = Game(week, b, True, False)
            games[b][week] = Game(week, a, False, False)
    for team, weeks in special.items():
        games[team] = weeks
    return games


def matchups(**special):
    return MatchupData(season=2026, schedule=schedule(**special), defense_factors=FACTORS)


def test_grades_ranks_and_byes():
    data = matchups()
    # D11 plays D00, the most generous defense, every playoff week.
    wr = playoff_schedules(data)[Position.WR]
    d11 = wr["D11"]
    assert d11.weeks == (15, 17) and [g.opponent for g in d11.games] == ["D00"] * 3
    assert all(g.grade == Grade.EASY and g.rank == 1 for g in d11.games)
    assert d11.rank == 1 and d11.grade == Grade.EASY and d11.factor == 1.3
    assert wr["D00"].rank == 12 and wr["D00"].grade == Grade.HARD  # faces D11, the stingiest

    # A bye is listed and counts as nothing: the most generous opponent twice doesn't make up
    # for a playoff week off, so the team isn't ranked easiest.
    data = matchups(D05={15: Game(15, "D00", True, False), 17: Game(17, "D00", True, False)})
    wr = playoff_schedules(data, positions=[Position.WR])[Position.WR]
    d05 = wr["D05"]
    assert d05.byes == [16] and d05.games[1].opponent is None and d05.games[1].grade is None
    assert d05.factor == round(2.6 / 3, 3)
    assert d05.rank > 6 and wr["D11"].rank == 1


def test_custom_weeks_and_no_schedule():
    data = matchups()
    custom = playoff_schedules(data, (14, 16))[Position.TE]["D11"]
    assert custom.weeks == (14, 16) and [g.week for g in custom.games] == [14, 15, 16]
    assert custom.byes == [14]  # the fixture has no week 14
    assert playoff_schedules(MatchupData()) == {pos: {} for pos in Position}


def test_tags_band_and_bye_rule():
    data = matchups(D10={15: Game(15, "D01", True, False), 17: Game(17, "D01", True, False)})
    wr = playoff_schedules(data)[Position.WR]
    assert playoff_tag(wr["D11"]) == ("easy_playoffs", "#1 easiest of 12, weeks 15-17")
    # D10 faces the 2nd most generous defense twice, but its week-16 bye makes it tough.
    assert wr["D10"].byes == [16]
    assert playoff_tag(wr["D10"]) == ("tough_playoffs", f"#{13 - wr['D10'].rank} hardest of 12, weeks 15-17 (the bye in week 16 counts as 0 points)")
    tough = playoff_tag(wr["D00"])
    assert tough == ("tough_playoffs", "#1 hardest of 12, weeks 15-17")
    assert playoff_tag(wr["D05"]) is None  # middle of the pack

    player = Player(id="x", name="X", position=Position.WR, team="D11", ros_projection=50)
    playoffs = playoff_schedules(data)
    assert [t.key for t in status_tags(player, None, 10, playoffs)] == ["easy_playoffs"]
    assert status_tags(player, None, 18, playoffs) == []  # the playoffs are over


def test_tiers_with_playoff_weeks():
    app.dependency_overrides[get_matchups] = lambda: (matchups(), {"season": 2026, "weeks": [10, 18]})
    resp = client.get("/tiers", params={"position": "WR", "playoff_weeks": "15-17"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["playoff_weeks"] == [15, 17]
    rows = [row for tier in body["tiers"] for row in tier["players"]]
    assert rows and all("playoffs" in row for row in rows)
    without = client.get("/tiers", params={"position": "WR"}).json()
    assert without["playoff_weeks"] is None
    assert all(row["playoffs"] is None for tier in without["tiers"] for row in tier["players"])


def test_invalid_playoff_weeks():
    for weeks in ("17-15", "13-17", "0-2", "17-19"):
        resp = client.get("/tiers", params={"position": "WR", "playoff_weeks": weeks})
        assert resp.status_code == 422 and resp.json()["code"] == "invalid_playoff_weeks", weeks
    for weeks in ("week15", "15", "15–17"):  # malformed values get the same code
        resp = client.get("/tiers", params={"position": "WR", "playoff_weeks": weeks})
        assert resp.status_code == 422 and resp.json()["code"] == "invalid_playoff_weeks", weeks


def test_tags_endpoint_lists_the_playoff_tags():
    body = client.get("/tags").json()
    keys = [t["key"] for t in body["tags"]]
    assert "easy_playoffs" in keys and "tough_playoffs" in keys


def test_tags_and_compare_take_the_leagues_playoff_weeks():
    app.dependency_overrides[get_matchups] = lambda: (matchups(), {"season": 2026, "weeks": [10, 18]})
    assert client.get("/tags", params={"playoff_weeks": "14-16"}).status_code == 200
    for route, params in (("/tags", {}), ("/players/compare", {"ids": ["a", "b"]})):
        bad = client.get(route, params={**params, "playoff_weeks": "17-15"})
        assert bad.status_code == 422 and bad.json()["code"] == "invalid_playoff_weeks", route


def test_playoff_tags_follow_the_weeks_asked_for():
    data = matchups()
    player = Player(id="x", name="X", position=Position.WR, team="D11", ros_projection=50)
    custom = playoff_schedules(data, (14, 16))
    assert custom[Position.WR]["D11"].weeks == (14, 16)
    # Week 14 has no games in the fixture, so D11 has a bye there and can't be tagged easy.
    assert custom[Position.WR]["D11"].byes == [14]
    assert [t.key for t in status_tags(player, None, 10, custom)] != ["easy_playoffs"]


def test_frontend_last_week_matches_the_servers():
    """league-store.js checks playoff weeks before sending them; its season end must match the API's."""
    import re
    from pathlib import Path

    from app.config import REGULAR_SEASON_END_WEEK

    source = (Path(__file__).resolve().parents[2] / "frontend" / "league-store.js").read_text(encoding="utf-8")
    assert int(re.search(r"const LAST_WEEK = (\d+);", source)[1]) == REGULAR_SEASON_END_WEEK


def test_defense_breakdown_has_playoff_weeks(tmp_path):
    from app.api.dependencies import get_defense_breakdowns
    from app.services.defense_breakdown import DefenseBreakdowns
    from tests.league_fixture import build_league

    path = tmp_path / "league.db"
    build_league(path).close()
    games = {"BUF": {15: Game(15, "MIA", True, False), 17: Game(17, "NYJ", False, False)},
             "MIA": {15: Game(15, "BUF", False, False)}}
    models = TeamModels(dst={"BUF": {15: ModelEstimate(9.0)}, "MIA": {15: ModelEstimate(7.0)}})
    app.dependency_overrides[get_defense_breakdowns] = lambda: DefenseBreakdowns(path)
    app.dependency_overrides[get_matchups] = lambda: (
        MatchupData(season=2025, schedule=games, team_models=models), {"season": 2025, "weeks": [1, 18]})
    body = client.get("/defenses/BUF").json()
    assert body["playoff_weeks"] == [15, 17]
    week15, week16, week17 = body["playoffs"]
    assert (week15["opponent"], week15["projection"], week15["rank"]) == ("MIA", 9.0, 1)
    assert week16["opponent"] is None  # bye
    assert week17["opponent"] == "NYJ" and week17["projection"] is None
    custom = client.get("/defenses/BUF", params={"playoff_weeks": "14-16"}).json()
    assert [g["week"] for g in custom["playoffs"]] == [14, 15, 16]
    assert client.get("/defenses/BUF", params={"playoff_weeks": "16-14"}).json()["code"] == "invalid_playoff_weeks"
