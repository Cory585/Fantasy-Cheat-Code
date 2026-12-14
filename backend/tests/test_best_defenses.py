"""Best defenses for a week: GET /defenses/week and StartSitAdvisor.rank."""

from fastapi.testclient import TestClient

from app.api.dependencies import get_matchups, get_player_repository
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.models.player import Player, Position
from app.services.matchups import Game, MatchupData
from app.services.special_teams import ModelEstimate, TeamModels
from app.services.start_sit import StartSitAdvisor

client = TestClient(app)
WEEK = 7


def dst(team, points):
    return Player(id=team, name=f"{team} D/ST", position=Position.DST, team=team, ros_projection=60.0,
                  weekly_projections={WEEK: {"sleeper": points, "espn": points}})


DEFENSES = [dst("BUF", 7.0), dst("MIA", 9.0), dst("NYJ", 5.0), dst("NE", 8.0), dst("KC", 6.0)]
SCHEDULE = {
    "BUF": {WEEK: Game(WEEK, "MIA", True, played=False)},
    "MIA": {WEEK: Game(WEEK, "BUF", False, played=False)},
    "NYJ": {WEEK: Game(WEEK, "NE", True, played=True)},
    "NE": {WEEK: Game(WEEK, "NYJ", False, played=True)},
    "KC": {6: Game(6, "DEN", True, played=True)},  # on bye in week 7
}


def use(models=None):
    data = MatchupData(season=2025, schedule=SCHEDULE, team_models=models or TeamModels())
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2025, "weeks": [6, 8]})
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(
        DEFENSES + [Player(id="wr", name="A receiver", position=Position.WR, team="BUF", ros_projection=90.0)]
    )


def test_rank_orders_by_expected_points():
    advisor = StartSitAdvisor(MatchupData(season=2025, schedule=SCHEDULE), 2025, (6, 8))
    ranked = advisor.rank([DEFENSES[0], DEFENSES[1]], WEEK)
    assert [pw.player.id for pw in ranked] == ["MIA", "BUF"]


def test_week_splits_upcoming_played_and_byes():
    use()
    resp = client.get("/defenses/week", params={"week": WEEK})
    assert resp.status_code == 200
    body = resp.json()
    assert (body["season"], body["week"]) == (2025, WEEK)
    assert [pw["player"]["id"] for pw in body["defenses"]] == ["MIA", "BUF"]  # no receivers
    assert body["defenses"][0]["matchup"]["opponent"] == "BUF"
    assert sorted(pw["player"]["id"] for pw in body["played"]) == ["NE", "NYJ"]
    assert all(pw["status"] == "played" for pw in body["played"])
    assert body["on_bye"] == ["KC"]


def test_the_matchup_model_can_reorder_the_week():
    # The model likes BUF's matchup far more than the providers do.
    use(TeamModels(dst={"BUF": {WEEK: ModelEstimate(12.0, (("opponent's Vegas total", 3.0),))},
                        "MIA": {WEEK: ModelEstimate(6.0)}}))
    body = client.get("/defenses/week", params={"week": WEEK}).json()
    top = body["defenses"][0]
    assert top["player"]["id"] == "BUF"
    assert top["projection"] > top["provider_projection"] == 7.0
    assert any(r["kind"] == "model" for r in top["reasons"])


def test_defaults_to_the_current_week_and_checks_the_range():
    use()
    assert client.get("/defenses/week").json()["week"] == WEEK  # week 6 is played
    resp = client.get("/defenses/week", params={"week": 9})
    assert resp.status_code == 422 and resp.json()["code"] == "invalid_week"
    assert client.get("/defenses/week", params={"week": 0}).json()["code"] == "invalid_request"


def test_sample_data_still_answers():
    body = client.get("/defenses/week").json()
    assert [pw["player"]["id"] for pw in body["defenses"]] == ["dst1"]


def test_a_final_without_a_score_yet_has_no_actual_points():
    use()
    played = client.get("/defenses/week", params={"week": WEEK}).json()["played"]
    assert played and all(pw["actual_points"] is None for pw in played)
