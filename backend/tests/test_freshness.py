"""How fresh each collected dataset is (/meta's `data`)."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.api import meta as meta_api
from app.api.dependencies import get_freshness, get_matchups
from app.data import db
from app.main import app
from app.services.freshness import INJURY_STALE_DAYS, Freshness, load_freshness
from app.services.matchups import Game, MatchupData

NOW = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)


def injury(team, week, season=2026):
    return {"gsis_id": f"{team}{week}", "season": season, "week": week, "season_type": "REG", "team": team,
            "name": "x", "position": "WR", "report_status": "Out", "practice_status": None, "primary_injury": None}


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.upsert(conn, "injuries", [injury("KC", 10), injury("KC", 11), injury("BUF", 10), injury("BUF", 9, season=2025)])
    db.upsert(conn, "game_weather", [
        {"espn_event_id": e, "season": 2026, "week": 11, "away_team": "BUF", "home_team": "KC", "kickoff": None,
         "venue": None, "city": None, "indoor": 0, "temperature_f": None, "wind_mph": None,
         "precip_probability": None, "precipitation_in": None, "fetched_at": at}
        for e, at in (("a", "2026-11-19T12:00:00+00:00"), ("b", "2026-11-20T06:00:00+00:00"))])
    for dataset, season, ran_at in [("injuries", 2026, "2026-11-19T09:00:00+00:00"),
                                    ("injuries", 2025, "2026-11-01T09:00:00+00:00"),
                                    ("games", 2026, "2026-11-18T09:00:00+00:00"),
                                    ("mystery", 2026, "2026-11-18T09:00:00+00:00")]:
        conn.execute("INSERT INTO collection_runs VALUES (?, ?, 1, ?)", (dataset, season, ran_at))
    return conn


def test_freshness_reads_runs_injury_weeks_and_forecasts(conn):
    fresh = load_freshness(conn, 2026)
    assert fresh.collected["injuries"] == "2026-11-19T09:00:00+00:00"  # this season's run
    assert fresh.injury_weeks == {"BUF": 10, "KC": 11}  # this season only
    assert fresh.weather_at == "2026-11-20T06:00:00+00:00"


def test_meta_lists_known_datasets_in_order_with_labels(conn):
    data = load_freshness(conn, 2026).as_meta(NOW, in_season=True)
    assert [d["dataset"] for d in data["datasets"]] == ["injuries", "games"]  # unknown ones left out
    assert data["datasets"][0]["label"] == "Injury report"
    assert data["injury_report"] == {"collected_at": "2026-11-19T09:00:00+00:00", "latest_week": 11,
                                     "teams": {"BUF": 10, "KC": 11}, "behind": ["BUF"], "stale": False}


def test_backfilling_an_older_season_doesnt_make_the_report_look_fresh(conn):
    later = "2026-11-20T17:00:00+00:00"
    conn.execute("INSERT OR REPLACE INTO collection_runs VALUES ('injuries', 2025, 1, ?)", (later,))
    conn.execute("INSERT OR REPLACE INTO collection_runs VALUES ('combine', 2025, 1, ?)", (later,))
    fresh = load_freshness(conn, 2026)
    assert fresh.collected["injuries"] == "2026-11-19T09:00:00+00:00"  # still this season's
    assert fresh.collected["combine"] == later  # not collected per season


def test_teams_on_bye_arent_behind(conn):
    playing = {11: {"KC", "DET"}}  # BUF is on bye in week 11
    data = load_freshness(conn, 2026).as_meta(NOW, True, lambda week: playing.get(week))
    assert data["injury_report"]["behind"] == []


@pytest.mark.parametrize("days, in_season, stale", [
    (INJURY_STALE_DAYS - 0.5, True, False),
    (INJURY_STALE_DAYS + 0.5, True, True),
    (INJURY_STALE_DAYS + 30, False, False),  # the season's over: an old report is expected
])
def test_injury_report_staleness(days, in_season, stale):
    collected = datetime.fromtimestamp(NOW.timestamp() - days * 86400, tz=timezone.utc).isoformat()
    fresh = Freshness(season=2026, collected={"injuries": collected})
    assert fresh.as_meta(NOW, in_season)["injury_report"]["stale"] is stale


def test_missing_tables_give_empty_freshness(tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / "empty.db")
    fresh = load_freshness(conn, 2026)
    assert fresh == Freshness(season=2026)
    assert fresh.as_meta(NOW, True) == {"datasets": [], "weather_at": None, "injury_report": {
        "collected_at": None, "latest_week": None, "teams": {}, "behind": [], "stale": False}}


def test_bad_timestamps_dont_break_staleness():
    assert Freshness(collected={"injuries": "not a time"}).as_meta(NOW, True)["injury_report"]["stale"] is False


client = TestClient(app)


def test_meta_includes_data_freshness(conn, monkeypatch):
    monkeypatch.setattr(meta_api, "now", lambda: NOW)
    fresh = load_freshness(conn, 2026)
    app.dependency_overrides[get_freshness] = lambda: fresh
    upcoming = MatchupData(season=2026, schedule={
        "KC": {11: Game(11, "BUF", True, True), 12: Game(12, "BUF", True, False)},
        "BUF": {11: Game(11, "KC", False, True)}})
    app.dependency_overrides[get_matchups] = lambda: (upcoming, {"season": 2026, "weeks": [1, 18]})
    data = client.get("/meta").json()["data"]
    assert data["weather_at"] == "2026-11-20T06:00:00+00:00"
    assert data["injury_report"]["teams"] == {"BUF": 10, "KC": 11}
    assert data["injury_report"]["stale"] is False  # collected 33 hours before NOW
    assert data["injury_report"]["behind"] == ["BUF"]  # BUF played week 11 and has no report for it


@pytest.mark.parametrize("schedule, expected", [
    ({}, False),  # no schedule
    ({"KC": {1: Game(1, "BUF", True, False)}}, False),  # preseason: nothing played yet
    ({"KC": {1: Game(1, "BUF", True, True), 2: Game(2, "LV", True, False)}}, True),
    ({"KC": {1: Game(1, "BUF", True, True)}}, False),  # every game played
])
def test_in_season(schedule, expected):
    assert meta_api._in_season(MatchupData(schedule=schedule)) is expected


def test_meta_without_a_database_still_has_an_empty_data_part():
    data = client.get("/meta").json()["data"]
    assert data["datasets"] == [] and data["injury_report"]["teams"] == {}
