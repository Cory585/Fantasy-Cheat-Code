"""Waiver wire: pickup scores, reasons, openings, the drop, and GET /waivers."""

import secrets

from fastapi.testclient import TestClient

from app.api.dependencies import get_injury_reports, get_matchups, get_player_repository, get_stat_tags
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.models.injuries import InjuryEntry
from app.models.player import Player, Position
from app.models.start_sit import LineupSlot
from app.models.tags import PlayerTag
from app.models.trade import LeagueSettings
from app.services.injury_report import InjuryReports
from app.services.matchups import Game, MatchupData
from app.services.start_sit import StartSitAdvisor
from app.services.valuation import ValuationService
from app.services.waivers import BONUS_GAMES, BONUSES, WaiverService

client = TestClient(app)
WEEK = 10


def wr(pid, team, ros, week=None, injury=None, espn_id=None):
    weekly = {WEEK: {"sleeper": week, "espn": week}} if week is not None else {}
    return Player(id=pid, name=f"WR {pid}", position=Position.WR, team=team, ros_projection=ros,
                  weekly_projections=weekly, injury_status=injury, espn_id=espn_id)


# A league of WRs: the starter "star" is out, "backup" is his teammate.
PLAYERS = [
    wr("star", "AAA", 0.0, injury="IR", espn_id=1),
    wr("backup", "AAA", 40.0, week=6.0, espn_id=2),
    wr("riser", "BBB", 45.0, week=7.0),
    wr("solid", "CCC", 60.0, week=9.0),
    wr("mine", "DDD", 90.0, week=12.0),
    wr("bench1", "EEE", 30.0, week=4.0),
    wr("bench2", "FFF", 20.0, week=3.0),
]
SCHEDULE = {team: {w: Game(w, "ZZZ", True, w < WEEK) for w in range(8, 19) if not (team == "FFF" and w == 12)}
            for team in ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")}
HISTORY = {"g1": {8: 18.0, 9: 20.0}, "g2": {8: 4.0, 9: 5.0}}


def matchups():
    return MatchupData(season=2026, schedule=SCHEDULE, history=HISTORY, gsis_by_espn={1: "g1", 2: "g2"})


def service(tags=None, injuries=None, players=PLAYERS):
    repo = InMemoryPlayerRepository(players)
    advisor = StartSitAdvisor(matchups(), 2026, (8, 18))
    return WaiverService(players, ValuationService(repo), advisor, tags or {}, {},
                         injuries if injuries is not None else [InjuryEntry(player_id="star", status="Injured reserve",
                                                                            injury="Knee")])


def test_rostered_players_never_appear_and_value_orders_the_rest():
    result = service(injuries=[]).candidates({"mine"}, LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    ids = [c.player.id for c in result]
    assert "mine" not in ids and "star" not in ids  # rostered; no projection
    assert ids[:2] == ["solid", "riser"]
    assert [c.rank for c in result] == list(range(1, len(result) + 1))
    assert result[0].over_replacement == 60.0 - 45.0  # replacement: the 2nd best WR in a 1-team, 1-WR league


def test_an_opening_and_rising_snaps_add_bonuses_with_reasons():
    tags = {"riser": [PlayerTag(key="snaps_rising", detail="72% of snaps, up from 40%")]}
    result = service(tags=tags).candidates({"mine"}, LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    by_id = {c.player.id: c for c in result}
    backup = by_id["backup"]
    assert backup.opening == "WR star"
    assert backup.bonus == BONUSES["opening"] * BONUS_GAMES
    assert any(r.kind == "opening" and "injured reserve (knee)" in r.text for r in backup.reasons)
    riser = by_id["riser"]
    assert riser.bonus == BONUSES["snaps_rising"] * BONUS_GAMES
    assert any(r.kind == "snaps_rising" and "72%" in r.text for r in riser.reasons)


def test_no_opening_when_the_injured_teammate_scored_less():
    low = [InjuryEntry(player_id="backup", status="Out")]  # backup (4.5 ppg) is out; nobody gains
    result = service(injuries=low).candidates(set(), LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    assert all(c.opening is None for c in result)


def test_week_horizon_uses_the_weeks_expected_points():
    result = service(injuries=[]).candidates({"mine"}, LeagueSettings(), horizon="week")
    assert [c.player.id for c in result][:2] == ["solid", "riser"]
    assert result[0].projection == 9.0 and result[0].over_replacement is None


def test_drop_skips_a_backup_needed_for_a_bye():
    roster = [p for p in PLAYERS if p.id in ("mine", "solid", "bench1", "bench2")]
    slots = {LineupSlot.WR: 3}
    drop = service().drop(roster, slots)
    # bench2 has the least value, but bench1 is the only one left... with 3 WR spots, starters are
    # mine, solid, bench1; bench2 is the bench. Dropping him leaves a full lineup every week.
    assert drop.player.id == "bench2"

    # With 2 spots, bench1 and bench2 are both bench; FFF (bench2) is on bye in week 12, so
    # bench1 can't go... no: bench2 has the least value and isn't needed when he's on bye.
    drop = service().drop(roster, {LineupSlot.WR: 2})
    assert drop.player.id == "bench2"


def test_drop_keeps_the_only_cover_for_a_bye():
    # Two WR spots and three WRs: whoever is benched covers the starter on bye in week 12.
    bye_starter = wr("byer", "FFF", 95.0, week=10.0)
    roster = [bye_starter, PLAYERS[4], PLAYERS[5]]  # byer, mine, bench1
    assert service(players=PLAYERS + [bye_starter]).drop(roster, {LineupSlot.WR: 2}) is None


def key_headers():
    return {"X-Profile-Key": secrets.token_urlsafe(32)}


def use(players=PLAYERS, injuries=None):
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(players)
    app.dependency_overrides[get_matchups] = lambda: (matchups(), {"season": 2026, "weeks": [8, 18]})
    app.dependency_overrides[get_stat_tags] = lambda: ({"riser": [PlayerTag(key="snaps_rising", detail="up")]}, 2026)
    entries = injuries if injuries is not None else [InjuryEntry(player_id="star", status="Injured reserve")]
    app.dependency_overrides[get_injury_reports] = lambda: InjuryReports(2026, {WEEK: entries}, [])


def test_endpoint_excludes_the_profiles_rosters_and_suggests_a_drop():
    use()
    headers = key_headers()
    league = client.post("/leagues", headers=headers,
                         json={"name": "Home", "roster": ["mine", "bench1", "bench2"],
                               "slots": {"QB": 0, "RB": 0, "WR": 2, "TE": 0, "FLEX": 0, "K": 0, "DST": 0}}).json()
    client.post("/leagues", headers=headers, json={"name": "Work", "roster": ["solid"]})
    resp = client.get("/waivers", headers=headers, params={"league": league["id"], "teams": 4})
    assert resp.status_code == 200
    body = resp.json()
    ids = [c["player"]["id"] for c in body["candidates"]]
    assert not {"mine", "bench1", "bench2", "solid"} & set(ids)
    assert body["excluded"] == 4 and body["league_id"] == league["id"] and body["teams"] == 4
    assert body["drop"]["player"]["id"] == "bench2"
    backup = next(c for c in body["candidates"] if c["player"]["id"] == "backup")
    assert backup["opening"] == "WR star"
    riser = next(c for c in body["candidates"] if c["player"]["id"] == "riser")
    assert any(r["kind"] == "snaps_rising" for r in riser["reasons"])


def test_endpoint_filters_and_errors():
    use()
    headers = key_headers()
    body = client.get("/waivers", headers=headers, params={"position": "QB"}).json()
    assert body["candidates"] == [] and body["drop"] is None
    assert client.get("/waivers").json()["code"] == "profile_key_required"
    missing = client.get("/waivers", headers=headers, params={"league": "nosuchleague1"})
    assert missing.status_code == 404 and missing.json()["code"] == "league_not_found"
    assert client.get("/waivers", headers=headers, params={"position": "FLEX"}).status_code == 422
    assert client.get("/waivers", headers=headers, params={"horizon": "season"}).status_code == 422


def test_sample_data_works_without_a_database():
    body = client.get("/waivers", headers=key_headers()).json()
    assert body["candidates"] and body["warnings"]
