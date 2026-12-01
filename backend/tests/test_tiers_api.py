from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_matchups, get_player_repository
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.services.matchups import MatchupData
from tests.test_tiers import POOL

client = TestClient(app)


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setattr("app.services.season.today", lambda: date(2026, 9, 20))  # week 2: before the synced weeks
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(POOL)
    app.dependency_overrides[get_matchups] = lambda: (MatchupData(), {"season": 2026, "weeks": [11, 17]})


def test_tiers_endpoint(pool):
    resp = client.get("/tiers", params={"position": "RB"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["position"] == "RB" and body["teams"] == 12
    assert [len(t["players"]) for t in body["tiers"]] == [2, 2]


def test_tiers_endpoint_week_defaults_to_the_current_week(pool):
    body = client.get("/tiers", params={"position": "WR", "horizon": "week"}).json()
    assert (body["horizon"], body["week"]) == ("week", 11)


def test_tiers_endpoint_flex(pool):
    body = client.get("/tiers", params={"position": "FLEX", "teams": 4}).json()
    assert body["metric"] == "value_over_replacement"


@pytest.mark.parametrize("params", [
    {},
    {"position": "SUPERFLEX"},
    {"position": "rb"},
    {"position": "RB", "teams": 3},
    {"position": "RB", "depth": 0},
    {"position": "RB", "horizon": "season"},
    {"position": "RB", "week": 11},  # week needs horizon=week
    {"position": "RB", "horizon": "week", "week": 3},  # outside the synced weeks
])
def test_tiers_endpoint_rejects_bad_input(pool, params):
    assert client.get("/tiers", params=params).status_code == 422


def test_week_tiers_leave_out_players_who_are_out(pool):
    # rb1 has the best week-11 projection but is ruled out; rb3 leads instead (#134).
    hurt = [p.model_copy(update={"injury_status": "O"}) if p.id == "rb1" else p for p in POOL]
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(hurt)
    body = client.get("/tiers", params={"position": "RB", "horizon": "week"}).json()
    ids = [p["player_id"] for t in body["tiers"] for p in t["players"]]
    assert "rb1" not in ids and ids[0] == "rb3"


def test_week_tiers_keep_players_whose_final_score_isnt_collected_yet(pool):
    # KC's week-11 game is final but no score is collected: keep KC's players at their
    # projection rather than dropping them off as 0 points.
    from app.services.matchups import Game

    played = MatchupData(season=2026, schedule={"KC": {11: Game(11, "DEN", True, True, gameday="2026-09-17")},
                                                "DEN": {11: Game(11, "KC", False, True, gameday="2026-09-17")}})
    app.dependency_overrides[get_matchups] = lambda: (played, {"season": 2026, "weeks": [11, 17]})
    body = client.get("/tiers", params={"position": "RB", "horizon": "week", "week": 11}).json()
    points = {p["player_id"]: p["points"] for t in body["tiers"] for p in t["players"]}
    assert points["rb1"] == 25


def test_week_tiers_show_each_players_game_and_its_environment(pool):
    from app.services.game_environment import Forecast
    from app.services.matchups import Game

    data = MatchupData(
        season=2026,
        schedule={"KC": {11: Game(11, "DEN", True, False, total=44.5)},
                  "DEN": {11: Game(11, "KC", False, False, total=44.5)}},
        forecasts={"KC": {11: Forecast(False, 35.0, 21.0, 10.0, "2026-11-20T00:00:00+00:00")}},
    )
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2026, "weeks": [11, 17]})
    week = client.get("/tiers", params={"position": "RB", "horizon": "week", "week": 11}).json()
    entries = {p["player_id"]: p for t in week["tiers"] for p in t["players"]}
    kc = next(p for p in entries.values() if p["team"] == "KC")
    assert (kc["opponent"], kc["home"]) == ("DEN", True)
    assert kc["environment"]["total"] == 44.5
    assert [b["label"] for b in kc["environment"]["badges"]] == ["Wind 21 mph"]
    # Rest of season: no single game to show.
    ros = client.get("/tiers", params={"position": "RB"}).json()
    assert all(p["environment"] is None and p["opponent"] is None for t in ros["tiers"] for p in t["players"])
