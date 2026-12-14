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
    tags = tags or {}
    return WaiverService(players, ValuationService(repo), advisor, lambda p: tags.get(p.id, []), {},
                         injuries if injuries is not None else [InjuryEntry(player_id="star", status="Injured reserve",
                                                                            injury="Knee")])


def test_rostered_players_never_appear_and_value_orders_the_rest():
    result = service(injuries=[]).candidates({"mine"}, LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    ids = [c.player.id for c in result]
    assert "mine" not in ids and "star" not in ids  # rostered; no projection
    assert ids[:2] == ["solid", "riser"]
    assert [c.rank for c in result] == list(range(1, len(result) + 1))
    # Replacement level is the best WR who wouldn't start (1 team, 1 WR spot: solid, behind mine),
    # and scores below it aren't floored at 0.
    assert result[0].over_replacement == 0.0 and result[1].over_replacement == 45.0 - 60.0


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


def test_an_injured_player_gets_no_opening_himself():
    both = [InjuryEntry(player_id="star", status="Injured reserve"), InjuryEntry(player_id="backup", status="Out")]
    result = service(injuries=both).candidates(set(), LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    backup = next(c for c in result if c.player.id == "backup")
    assert backup.opening is None and backup.bonus == 0


def test_no_opening_when_the_injured_teammate_scored_less():
    low = [InjuryEntry(player_id="backup", status="Out")]  # backup (4.5 ppg) is out; nobody gains
    result = service(injuries=low).candidates(set(), LeagueSettings(num_teams=1, roster_slots={"WR": 1}))
    assert all(c.opening is None for c in result)


def test_week_horizon_uses_the_weeks_expected_points():
    result = service(injuries=[]).candidates({"mine"}, LeagueSettings(num_teams=1, roster_slots={"WR": 1}),
                                             horizon="week")
    assert [c.player.id for c in result][:2] == ["solid", "riser"]
    # The week's replacement level: the best weekly projection left after mine (12) starts.
    assert result[0].projection == 9.0 and result[0].over_replacement == 0.0
    assert "fewer than a replacement-level WR" in result[1].reasons[0].text


def test_week_horizon_leaves_out_players_on_bye():
    on_bye = Player(id="idle", name="Idle", position=Position.WR, team="GGG", ros_projection=80.0, bye_week=WEEK,
                    weekly_projections={WEEK: {"sleeper": 15.0}})  # no schedule for GGG: its bye week counts
    result = service(injuries=[], players=PLAYERS + [on_bye]).candidates(set(), LeagueSettings(), horizon="week")
    assert "idle" not in [c.player.id for c in result]


def test_week_ranks_positions_against_their_own_replacement_level():
    qb = Player(id="qb", name="QB", position=Position.QB, team="CCC", ros_projection=200,
                weekly_projections={WEEK: {"sleeper": 15.0, "espn": 15.0}})
    qb2 = Player(id="qb2", name="QB 2", position=Position.QB, team="BBB", ros_projection=190,
                 weekly_projections={WEEK: {"sleeper": 13.0, "espn": 13.0}})
    qb3 = Player(id="qb3", name="QB 3", position=Position.QB, team="AAA", ros_projection=195,
                 weekly_projections={WEEK: {"sleeper": 14.0, "espn": 14.0}})
    league = LeagueSettings(num_teams=1, roster_slots={"QB": 1, "WR": 1})
    players = PLAYERS + [qb, qb2, qb3]
    result = service(injuries=[], players=players).candidates({"mine", "qb", "qb3"}, league, horizon="week")
    # The free QB scores 13, more than solid's 9, but he's 1 below the QB replacement level
    # (14) while solid is at the WR level, so the WR ranks first.
    assert [c.player.id for c in result][:2] == ["solid", "qb2"]


def test_drop_takes_the_least_valuable_bench_player():
    roster = [p for p in PLAYERS if p.id in ("mine", "solid", "bench1", "bench2")]
    slots = {LineupSlot.WR: 3}
    # Three WR spots: mine, solid, and bench1 start, so bench2 is the only bench player.
    assert service().drop(roster, slots).player.id == "bench2"
    # Two spots: bench1 and bench2 both sit, and bench2 has the least value.
    assert service().drop(roster, {LineupSlot.WR: 2}).player.id == "bench2"


def test_an_out_starter_only_needs_cover_this_week():
    # mine is Out now; bench1 covers him this week, but he's back next week, so bench2 can go.
    out_starter = wr("mine", "DDD", 90.0, week=0.0, injury="O")
    roster = [out_starter, PLAYERS[3], PLAYERS[5], PLAYERS[6]]  # mine (O), solid, bench1, bench2
    assert service(players=PLAYERS[:4] + [out_starter] + PLAYERS[5:]).drop(roster, {LineupSlot.WR: 2}).player.id == "bench2"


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
    # Only the chosen league's roster is off the wire: "solid" is on the Work team, not Home's.
    assert not {"mine", "bench1", "bench2"} & set(ids) and "solid" in ids
    assert body["excluded"] == 3 and body["league_id"] == league["id"] and body["teams"] == 4
    assert any("Availability isn't checked" in w for w in body["warnings"])
    everywhere = client.get("/waivers", headers=headers, params={"teams": 4}).json()
    assert "solid" not in [c["player"]["id"] for c in everywhere["candidates"]] and everywhere["excluded"] == 4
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
    # A league with no bench gets no drop, and says why.
    league = client.post("/leagues", headers=headers, json={
        "name": "Tight", "roster": ["bench2"],
        "slots": {"QB": 0, "RB": 0, "WR": 1, "TE": 0, "FLEX": 0, "K": 0, "DST": 0}}).json()
    body = client.get("/waivers", headers=headers, params={"league": league["id"]}).json()
    assert body["drop"] is None and any("No drop to suggest" in w for w in body["warnings"])
    assert client.get("/waivers").json()["code"] == "profile_key_required"
    missing = client.get("/waivers", headers=headers, params={"league": "nosuchleague1"})
    assert missing.status_code == 404 and missing.json()["code"] == "league_not_found"
    assert client.get("/waivers", headers=headers, params={"position": "FLEX"}).status_code == 422
    assert client.get("/waivers", headers=headers, params={"horizon": "season"}).status_code == 422


def test_sample_data_works_without_a_database():
    body = client.get("/waivers", headers=key_headers()).json()
    assert body["candidates"] and body["warnings"]


def test_service_worker_saves_every_page_it_precaches():
    """A PRIVATE prefix also matches the pages under it (`/waivers` matches `/waivers/`), which
    would stop the service worker saving or serving them."""
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "frontend" / "sw.js").read_text(encoding="utf-8")
    private = re.findall(r'"(/[^"]*)"', re.search(r"const PRIVATE = \[(.*?)\];", source, re.S)[1])
    shell = re.findall(r'"(/[^"]*)"', re.search(r"const SHELL = \[(.*?)\];", source, re.S)[1])
    assert private and shell
    clashes = [path for path in shell for prefix in private if path == prefix or path.startswith(prefix + "/")]
    assert not clashes, f"PRIVATE prefixes catch these precached files: {clashes}"


def test_an_imported_league_sets_the_size_and_leaves_out_every_team_in_it():
    from app.api.dependencies import get_league_store
    from app.data.league_store import owner_for
    from app.models.league import LeagueImport
    from app.models.league_import import LeagueMate

    use()
    headers = key_headers()
    league = client.post("/leagues", headers=headers, json={"name": "Home", "roster": ["mine"]}).json()
    # What an import of a 10-team league saves: its size, and the other team's roster.
    store = app.dependency_overrides[get_league_store]()
    store.import_league(
        owner_for(headers["X-Profile-Key"]), league["id"], "Home", None, ["mine"], {"teams": 10},
        LeagueImport(provider="sleeper", league_id="1", season=2026, team_id="1", team_name="Me",
                     league_name="Home", synced="2026-01-01T00:00:00Z"),
        [LeagueMate(id="1", name="Me", roster=["mine"], mine=True),
         LeagueMate(id="2", name="Them", roster=["solid", "riser"], mine=False)])
    body = client.get("/waivers", headers=headers, params={"league": league["id"]}).json()
    ids = [c["player"]["id"] for c in body["candidates"]]
    assert body["teams"] == 10  # the league's size, not the default 12
    assert not {"mine", "solid", "riser"} & set(ids) and "backup" in ids
    assert not any("Availability isn't checked" in w for w in body["warnings"])  # it was checked
    # A size asked for still wins.
    assert client.get("/waivers", headers=headers, params={"league": league["id"], "teams": 8}).json()["teams"] == 8

