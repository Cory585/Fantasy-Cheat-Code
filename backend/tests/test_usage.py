"""A player's usage by week: shares of his team's totals, missed games and byes, callouts."""

import json

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_player_repository, get_usage_data
from app.data import db
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.models.player import Player, Position
from app.models.trade import ScoringFormat
from app.models.usage import UsageWeek
from app.services.tags import snaps_rising
from app.services.usage import UsageData, callouts

SEASON = 2026
WR = Player(id="wr", name="Wide Out", position=Position.WR, team="AAA", espn_id=11, ros_projection=100)
K = Player(id="k", name="Kicker", position=Position.K, team="AAA", espn_id=12, ros_projection=100)


def week_stats(gsis, team, week, targets=0, carries=0, ppr=10.0, opponent="ZZZ"):
    return {"gsis_id": gsis, "season": SEASON, "week": week, "season_type": "REG", "name": gsis, "position": "WR",
            "team": team, "opponent": opponent, "fantasy_points": ppr - 3, "fantasy_points_ppr": ppr,
            "stats": json.dumps({"targets": targets, "carries": carries})}


def game(week, away, home, played=True):
    score = 20 if played else None
    return {"game_id": f"{SEASON}_{week:02d}_{away}_{home}", "season": SEASON, "game_type": "REG", "week": week,
            "gameday": None, "gametime": None, "away_team": away, "home_team": home, "away_score": score,
            "home_score": score, "spread_line": None, "total_line": None, "roof": None, "surface": None,
            "temp": None, "wind": None, "div_game": None, "espn_id": None}


@pytest.fixture
def path(tmp_path):
    """AAA plays weeks 1, 2, 3, and 5 (bye in 4), and week 6 isn't played yet. The receiver
    plays 1, 2, and 5, and misses 3."""
    path = tmp_path / "fantasy.db"
    conn = db.connect(path)
    db.upsert(conn, "players", [{"gsis_id": "g-wr", "espn_id": 11, "pfr_id": "p-wr", "name": "Wide Out",
                                 "position": "WR", "rookie_season": 2024}])
    db.upsert(conn, "games", [game(1, "AAA", "BBB"), game(2, "CCC", "AAA"), game(3, "AAA", "DDD"),
                              game(5, "EEE", "AAA"), game(6, "AAA", "FFF", played=False),
                              game(4, "BBB", "CCC")])
    db.upsert(conn, "player_week_stats", [
        week_stats("g-wr", "AAA", 1, targets=5, carries=1, ppr=12.0, opponent="BBB"),
        week_stats("g-mate", "AAA", 1, targets=15, carries=19),
        week_stats("g-wr", "AAA", 2, targets=8, ppr=18.5, opponent="CCC"),
        week_stats("g-mate", "AAA", 2, targets=12, carries=20),
        week_stats("g-mate", "AAA", 3, targets=20, carries=25),
        week_stats("g-wr", "AAA", 5, targets=10, ppr=20.0, opponent="EEE"),
        week_stats("g-mate", "AAA", 5, targets=10, carries=30),
        week_stats("g-other", "BBB", 1, targets=40, carries=40),  # another team: never in AAA's totals
    ])
    db.upsert(conn, "snap_counts", [
        {"pfr_id": "p-wr", "game_id": f"{SEASON}_{w:02d}_x", "season": SEASON, "week": w, "name": "Wide Out",
         "position": "WR", "team": "AAA", "opponent": None, "offense_snaps": None, "offense_pct": pct,
         "defense_snaps": None, "defense_pct": None, "st_snaps": None, "st_pct": None}
        for w, pct in ((1, 0.55), (2, 72.0), (5, 0.9))])  # week 2 as a percentage, as some rows are
    db.upsert(conn, "player_game_usage", [
        {"game_id": f"g{w}", "gsis_id": "g-wr", "season": SEASON, "week": w, "season_type": "REG", "team": "AAA",
         "targets": None, "targets_left": None, "targets_middle": None, "targets_right": None, "air_yards": air,
         "deep_targets": None, "behind_los_targets": None, "red_zone_targets": rz, "end_zone_targets": None,
         "third_down_targets": None, "carries": None, "red_zone_carries": 0, "goal_line_carries": None}
        for w, air, rz in ((1, 60.0, 1), (2, 95.5, 2))])
    conn.close()
    return path


def test_weeks_mark_played_missed_and_bye(path):
    usage = UsageData(path, SEASON).usage(WR)
    assert usage.available
    assert [(w.week, w.status) for w in usage.weeks] == [(1, "played"), (2, "played"), (3, "missed"),
                                                         (4, "bye"), (5, "played")]  # 6 isn't played yet
    missed = usage.weeks[2]
    assert missed.opponent == "DDD" and missed.targets is None and missed.snap_pct is None


def test_shares_are_of_the_teams_totals_that_game(path):
    one, two, *_ , five = UsageData(path, SEASON).usage(WR).weeks
    assert (one.targets, one.target_share) == (5, 0.25)  # 5 of AAA's 20
    assert (one.carries, one.carry_share) == (1, 0.05)  # 1 of 20
    assert two.target_share == 0.4  # 8 of 20
    assert five.target_share == 0.5
    assert (one.snap_pct, two.snap_pct) == (0.55, 0.72)  # percentages read as shares
    assert (one.air_yards, two.red_zone_targets) == (60.0, 2)
    assert five.air_yards is None  # no play-by-play row: a gap, not a zero


def test_points_follow_the_scoring(path):
    assert UsageData(path, SEASON, ScoringFormat.PPR).usage(WR).weeks[0].points == 12.0
    assert UsageData(path, SEASON, ScoringFormat.STANDARD).usage(WR).weeks[0].points == 9.0


@pytest.mark.parametrize("player", [K, WR.model_copy(update={"espn_id": None}),
                                    WR.model_copy(update={"espn_id": 999})])
def test_unavailable_for_kickers_and_unknown_players(path, player):
    usage = UsageData(path, SEASON).usage(player)
    assert not usage.available and usage.weeks == []


def test_unavailable_without_a_database(tmp_path):
    assert not UsageData(tmp_path / "missing.db", SEASON).usage(WR).available
    assert not UsageData(None, SEASON).usage(WR).available


def played(*snaps):
    return [UsageWeek(week=i + 1, status="played", snap_pct=s) for i, s in enumerate(snaps)]


def test_rising_snaps_are_called_out_by_the_tags_rule():
    weeks = played(0.40, 0.42, 0.45, 0.60, 0.70, 0.75)
    assert snaps_rising([w.snap_pct for w in weeks])  # the tag fires...
    found = callouts(weeks)
    assert found[0] == "Snap share is up from 42% to 68% over the last 3 games (the Snaps rising tag)."  # ...and so does this
    assert found[1] == "Snap share up 5 games in a row (40% → 75%)."  # every game rose


def test_no_callouts_for_a_steady_role():
    assert callouts(played(0.80, 0.82, 0.79, 0.81, 0.80)) == []
    assert callouts(played(0.5, 0.6)) == []  # too few games


def test_missed_weeks_dont_break_a_streak():
    weeks = played(0.50, 0.55) + [UsageWeek(week=3, status="missed")] + [
        UsageWeek(week=4, status="played", snap_pct=0.60), UsageWeek(week=5, status="played", snap_pct=0.70)]
    assert callouts(weeks)[-1] == "Snap share up 3 games in a row (50% → 70%)."


client = TestClient(app)


def test_usage_endpoint(path):
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository([WR, K])
    app.dependency_overrides[get_usage_data] = lambda: UsageData(path, SEASON)
    body = client.get("/players/wr/usage").json()
    assert body["available"] and body["season"] == SEASON
    assert [w["status"] for w in body["weeks"]] == ["played", "played", "missed", "bye", "played"]
    assert client.get("/players/k/usage").json()["available"] is False
    assert client.get("/players/nope/usage").status_code == 404


def test_usage_endpoint_without_collected_data():
    body = client.get("/players/rb1/usage").json()
    assert body == {"player_id": "rb1", "season": None, "available": False, "weeks": [], "callouts": []}
