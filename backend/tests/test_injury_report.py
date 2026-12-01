import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_injury_reports
from app.data import db
from app.main import app
from app.models.player import Player
from app.services.injury_report import build_reports

client = TestClient(app)

PLAYERS = [
    Player(id="wr1", name="Wide One", position="WR", team="AAA", espn_id=1),
    Player(id="rb1", name="Back One", position="RB", team="AAA", espn_id=2),
    Player(id="te1", name="Tight One", position="TE", team="BBB", espn_id=3),
    Player(id="qb1", name="Passer One", position="QB", team="BBB", espn_id=4, injury_status="IR"),
    # Synced as Questionable but not on any report: newer than the report, so not "still on it".
    Player(id="k1", name="Kicker One", position="K", team="BBB", espn_id=5, injury_status="Q"),
]


def report(gsis, week, team, status=None, practice=None, injury="Knee"):
    return {"gsis_id": gsis, "season": 2026, "week": week, "season_type": "REG", "team": team, "name": gsis,
            "position": "WR", "report_status": status, "practice_status": practice, "primary_injury": injury}


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "f.db")
    db.upsert(conn, "players", [{"gsis_id": f"g{i}", "name": f"P{i}", "espn_id": i} for i in range(1, 5)])
    db.upsert(conn, "injuries", [
        report("g1", 1, "AAA", "Questionable", "Limited Participation in Practice"),
        report("g1", 2, "AAA", "Out", "Did Not Participate In Practice"),        # still on: not new
        report("g2", 2, "AAA", None, "Limited Participation in Practice", "Ankle"),  # new in week 2
        report("g2", 1, "AAA", None, "Full Participation in Practice"),          # full practice: not injured
        report("g3", 1, "BBB", "Questionable"),
        # BBB has a bye in week 2, so week 3 compares with week 1: te1 isn't new.
        report("g3", 3, "BBB", "Doubtful"),
        report("g4", 3, "BBB", None, "Did Not Participate In Practice", "Not injury related - resting player"),
        report("g4", 1, "BBB", "Note", "Full Participation in Practice"),  # not a game status
    ])
    yield conn
    conn.close()


def by_id(entries):
    return {e.player_id: e for e in entries}


def test_new_injuries_compare_with_the_teams_previous_report(conn):
    reports = build_reports(conn, 2026, PLAYERS)
    assert sorted(reports.weeks) == [1, 2, 3]
    week1 = by_id(reports.weeks[1])
    assert set(week1) == {"wr1", "te1"} and not any(e.new for e in week1.values())  # nothing before week 1
    week2 = by_id(reports.weeks[2])
    assert week2["rb1"].new and week2["rb1"].practice == "Limited in practice" and week2["rb1"].injury == "Ankle"
    assert not week2["wr1"].new and week2["wr1"].last_week == "Questionable"
    week3 = by_id(reports.weeks[3])
    assert not week3["te1"].new and week3["te1"].last_week == "Questionable"  # bye in week 2
    assert "qb1" not in week3  # a rest day isn't an injury
    assert "qb1" not in week1  # nor is a "Note" with a full practice


def test_teams_yet_to_file_carry_their_last_report_into_the_latest_week(conn):
    reports = build_reports(conn, 2026, PLAYERS)
    latest = by_id(reports.week(3))
    # AAA filed weeks 1 and 2 but not 3 yet: its week 2 report stands in, marked as week 2.
    assert latest["wr1"].week == 2 and latest["rb1"].week == 2 and latest["rb1"].new
    assert latest["te1"].week == 3
    assert "wr1" not in by_id(reports.weeks[3])  # the week's own report is unchanged


def test_latest_week_adds_synced_long_term_injuries(conn):
    reports = build_reports(conn, 2026, PLAYERS)
    latest = by_id(reports.week(3))
    assert latest["qb1"].status == "Injured reserve" and latest["qb1"].source == "status"
    assert "qb1" not in by_id(reports.week(2))  # only the latest week
    assert "k1" not in latest  # a synced Questionable isn't a long-term injury


def test_without_a_database_only_synced_statuses(conn):
    reports = build_reports(None, 2026, PLAYERS)
    assert reports.latest_week() is None
    assert [e.player_id for e in reports.week(None)] == ["qb1", "k1"]  # most serious first, not player order


def test_api(conn):
    reports = build_reports(conn, 2026, PLAYERS)  # here: the test's connection is single-threaded
    app.dependency_overrides[get_injury_reports] = lambda: reports
    body = client.get("/injuries").json()
    assert body["week"] == 3 and body["weeks"] == [1, 2, 3] and body["season"] == 2026
    # rb1 is new (from AAA's week 2 report, carried over); then the most serious first.
    assert [p["player_id"] for p in body["players"]] == ["rb1", "qb1", "wr1", "te1"]
    assert client.get("/injuries?week=2").json()["players"][0] == {
        "player_id": "rb1", "status": None, "practice": "Limited in practice", "injury": "Ankle", "new": True,
        "week": 2, "last_week": None, "source": "report"}
    missing = client.get("/injuries?week=9")
    assert missing.status_code == 404 and missing.json()["code"] == "no_injury_report"
    assert client.get("/injuries?week=0").status_code == 422


def test_api_without_reports():
    reports = build_reports(None, 2026, PLAYERS)
    app.dependency_overrides[get_injury_reports] = lambda: reports
    body = client.get("/injuries").json()
    assert body["week"] is None and body["weeks"] == [] and [p["player_id"] for p in body["players"]] == ["qb1", "k1"]


def test_loader_handles_a_broken_database(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("not a database")
    with pytest.raises(sqlite3.DatabaseError):
        build_reports(sqlite3.connect(bad), 2026, PLAYERS)
