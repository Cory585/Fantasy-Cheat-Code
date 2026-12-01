"""Two to four players side by side."""

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_outlooks, get_player_repository, get_stat_tags, get_usage_data
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.models.compare import ComparedPlayer
from app.models.player import Player, PlayerOutlook, Position
from app.models.tags import PlayerTag
from app.models.usage import PlayerUsage, UsageWeek
from app.services.compare import leaders

A = Player(id="a", name="Alpha", position=Position.WR, team="AAA", ros_projection=150)
B = Player(id="b", name="Bravo", position=Position.WR, team="BBB", ros_projection=120, injury_status="Q")
C = Player(id="c", name="Charlie", position=Position.RB, team="CCC", ros_projection=90)
POOL = [A, B, C, Player(id="d", name="Delta", position=Position.TE, team="DDD", ros_projection=80),
        Player(id="e", name="Echo", position=Position.QB, team="EEE", ros_projection=70)]


def played(week, points, rz_t=None, rz_c=None):
    return UsageWeek(week=week, status="played", points=points, red_zone_targets=rz_t, red_zone_carries=rz_c)


class FakeUsage:
    WEEKS = {
        "a": [played(1, 10), played(2, 20), UsageWeek(week=3, status="bye"), played(4, 12, 1, 0), played(5, 14, 2, 1),
              played(6, 16, 0, 0)],
        "b": [played(1, 25), played(2, 5), UsageWeek(week=3, status="missed"), played(4, 30, 3, 0)],
    }

    def usage(self, player):
        weeks = self.WEEKS.get(player.id)
        return PlayerUsage(player_id=player.id, season=2026, available=weeks is not None, weeks=weeks or [])


@pytest.fixture(autouse=True)
def served():
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(POOL)
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage()
    app.dependency_overrides[get_outlooks] = lambda: {
        "a": PlayerOutlook(provider_projection=150, adjusted_projection=160, games_remaining=6, sos_rank=3, sos_teams=32),
        "b": PlayerOutlook(provider_projection=120, adjusted_projection=118, games_remaining=6, sos_rank=30, sos_teams=32),
    }
    app.dependency_overrides[get_stat_tags] = lambda: ({"a": [PlayerTag(key="slot", detail="40% inside")]}, 2026)


client = TestClient(app)


def by_id(body):
    return {p["player"]["id"]: p for p in body["players"]}


def test_rows_for_each_player():
    body = client.get("/players/compare", params=[("ids", "a"), ("ids", "b"), ("ids", "c")]).json()
    assert [p["player"]["id"] for p in body["players"]] == ["a", "b", "c"]  # in the order asked
    rows = by_id(body)
    a, b, c = rows["a"], rows["b"], rows["c"]
    assert a["ros_projection"] == 160.0  # the adjusted projection, as trade values use it
    assert (a["games"], a["ppg_season"], a["ppg_recent"]) == (5, 14.4, 15.5)  # last 4 played: 20, 12, 14, 16
    assert a["red_zone_touches"] == 4  # weeks without play-by-play are left out, not counted as 0
    assert (a["schedule_rank"], a["schedule_label"]) == (3, "easy")
    assert [t["key"] for t in a["tags"]] == ["slot", "easy_schedule"]
    assert b["player"]["injury_status"] == "Q" and "injury" in [t["key"] for t in b["tags"]]
    assert (b["games"], b["ppg_season"]) == (3, 20.0)
    assert c["ppg_season"] is None and c["red_zone_touches"] is None and not c["usage"]["available"]


def test_leaders_name_the_best_in_each_row():
    body = client.get("/players/compare", params=[("ids", "a"), ("ids", "b")]).json()
    assert body["leaders"] == {"ros_projection": ["a"], "ppg_season": ["b"], "ppg_recent": ["b"],
                               "red_zone_touches": ["a"], "schedule": ["a"]}


def compared(pid, **values):
    player = Player(id=pid, name=pid, position=Position.WR, team="AAA", ros_projection=1)
    return ComparedPlayer(player=player, usage=PlayerUsage(player_id=pid, available=False),
                          ros_projection=values.pop("ros", 1), **values)


def test_ties_share_a_row_and_an_all_way_tie_has_no_leader():
    rows = [compared("x", ros=10, ppg_season=12.0), compared("y", ros=10, ppg_season=9.0), compared("z", ros=8)]
    found = leaders(rows)
    assert found["ros_projection"] == ["x", "y"]
    assert found["ppg_season"] == ["x"]  # z has no value: not counted
    assert "ros_projection" not in leaders(rows[:2])  # everyone ties: nothing to point out
    assert "red_zone_touches" not in found  # nobody has one


def test_schedule_and_red_zone_leaders_only_within_a_position():
    wr = compared("wr", schedule_rank=5, schedule_teams=32, red_zone_touches=9)
    rb = compared("rb", schedule_rank=8, schedule_teams=32, red_zone_touches=20)
    rb.player = rb.player.model_copy(update={"position": Position.RB})
    found = leaders([wr, rb])
    assert "schedule" not in found and "red_zone_touches" not in found  # ranked on different lists
    other_wr = compared("wr2", schedule_rank=9, schedule_teams=32, red_zone_touches=3)
    assert leaders([wr, other_wr])["schedule"] == ["wr"]


def test_one_value_isnt_a_best():
    assert "ppg_season" not in leaders([compared("x", ppg_season=10.0), compared("y")])


def test_four_players_is_the_limit():
    four = [("ids", pid) for pid in "abcd"]
    assert client.get("/players/compare", params=four).status_code == 200
    five = client.get("/players/compare", params=four + [("ids", "e")])
    assert five.status_code == 422 and five.json() == {
        "detail": "Compare up to 4 players at a time.", "code": "too_many_players"}


def test_needs_two_different_players():
    one = client.get("/players/compare", params=[("ids", "a"), ("ids", "a")])
    assert one.status_code == 422 and one.json()["code"] == "too_few_players"
    assert client.get("/players/compare").status_code == 422


def test_unknown_or_bad_ids():
    assert client.get("/players/compare", params=[("ids", "a"), ("ids", "zz")]).json()["code"] == "player_not_found"
    assert client.get("/players/compare", params=[("ids", "a"), ("ids", "bad id")]).status_code == 422


def test_compare_isnt_taken_for_a_player_id():
    # /players/{id} is declared after /players/compare.
    assert client.get("/players/compare", params=[("ids", "a"), ("ids", "b")]).json()["players"]
