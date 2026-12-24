"""Waiver claim odds from an imported league's waiver order, pickup tiers, and roster rates."""

import sqlite3

import pytest

from app.api.dependencies import get_league_store, get_ownership
from app.data.league_store import owner_for
from app.data.ownership import Ownership, OwnershipTable, load_ownership
from app.main import app
from app.models.league import LeagueImport
from app.models.league_import import LeagueMate
from app.models.player import Player, Position
from app.models.waivers import WaiverCandidate
from app.services.waiver_claims import FIRST_CHOICE, MAX_CHANCE, NEXT_CHOICE, claim_odds, demand, teams_ahead, unwanted
from tests.test_waivers import client, key_headers, use


def mate(id, position, roster=(), mine=False):
    return LeagueMate(id=id, name=f"Team {id}", roster=list(roster), waiver_position=position, mine=mine)


def pickup(pid, position=Position.WR, projection=50.0, espn_id=None, team="AAA"):
    player = Player(id=pid, name=pid, position=position, team=team, ros_projection=projection, espn_id=espn_id)
    return WaiverCandidate(player=player, rank=0, score=0, projection=projection, over_replacement=0, bonus=0, reasons=[])


def nothing(*_):
    return 0.0


def test_teams_ahead_follow_the_order():
    mates = [mate("me", 3, mine=True), mate("c", 4), mate("b", 2), mate("a", 1), mate("none", None)]
    assert [m.id for m in teams_ahead(mates)] == ["a", "b"]
    assert teams_ahead([mate("me", 1, mine=True), mate("a", 2)]) == []  # first claim
    assert teams_ahead([mate("me", None, mine=True), mate("a", None)]) is None  # FAAB
    assert teams_ahead([]) is None  # never imported


def test_each_team_ahead_lowers_the_odds_of_the_player_they_all_want():
    available = [pickup("star"), pickup("next"), pickup("last")]  # no rates: the list's order stands in
    one = claim_odds([mate("a", 1)], available, OwnershipTable(), nothing)
    assert one["star"].chance == pytest.approx(1 - FIRST_CHOICE)
    assert one["next"].chance == pytest.approx(1 - FIRST_CHOICE * NEXT_CHOICE, abs=0.026)  # to the nearest 5%
    two = claim_odds([mate("a", 1), mate("b", 2)], available, OwnershipTable(), nothing)
    assert two["star"].chance < one["star"].chance and two["star"].teams_ahead == 2
    assert two["star"].rivals == ["Team a", "Team b"]
    assert all(0 < o.chance <= MAX_CHANCE for o in two.values())


def test_a_team_wants_what_its_lineup_needs():
    available = [pickup("a_bit_better"), pickup("needed")]
    odds = claim_odds([mate("a", 1, roster=["x"])], available, OwnershipTable({1: Ownership(1, 0)}), nothing)
    assert odds["a_bit_better"].chance < odds["needed"].chance
    rates = OwnershipTable({1: Ownership(50, 0), 2: Ownership(45, 0)})
    available = [pickup("popular", espn_id=1), pickup("needed", espn_id=2)]
    need = lambda team, c: 20.0 if c.player.id == "needed" else 0.0  # noqa: E731
    odds = claim_odds([mate("a", 1, roster=["x"])], available, rates, need)
    assert odds["needed"].chance < odds["popular"].chance
    # A team whose roster isn't known wants what everyone wants.
    odds = claim_odds([mate("a", 1)], available, rates, need)
    assert odds["popular"].chance < odds["needed"].chance


def test_demand_counts_roster_rate_and_adds_and_discounts_streamers():
    available = [pickup("held", espn_id=1), pickup("rising", espn_id=2), pickup("dropped", espn_id=3),
                 pickup("kicker", Position.K, espn_id=4), pickup("dst", Position.DST, team="HOU"), pickup("unknown")]
    rates = OwnershipTable({1: Ownership(40, 0), 2: Ownership(30, 10), 3: Ownership(40, -10), 4: Ownership(40, 0)},
                           {"HOU": Ownership(60, 0)})
    assert demand(available, rates) == {"held": 40, "rising": 80, "dropped": 40, "kicker": 20, "dst": 30, "unknown": 0}


def test_a_claim_is_certain_only_when_nobody_is_ahead():
    assert unwanted([]).chance == 1.0
    assert unwanted([mate("a", 1)]).chance == MAX_CHANCE
    assert claim_odds([], [pickup("star")], OwnershipTable(), nothing) == {}


def test_load_ownership_reads_the_latest_snapshot():
    conn = sqlite3.connect(":memory:")
    assert not load_ownership(conn)  # not collected
    conn.execute("CREATE TABLE espn_player_market (espn_id, position, team, snapshot_date, percent_owned, percent_change)")
    conn.executemany("INSERT INTO espn_player_market VALUES (?, ?, ?, ?, ?, ?)", [
        (1, "RB", "SF", "2026-11-01", 90.0, 1.0), (1, "RB", "SF", "2026-11-02", 50.0, None),
        (2, "WR", "SF", "2026-11-02", None, None), (-16034, "DST", "HOU", "2026-11-02", 83.0, 3.0)])
    table = load_ownership(conn)
    assert table.players == {1: Ownership(50.0, 0.0)}
    assert table.get(pickup("d", Position.DST, team="HOU").player) == Ownership(83.0, 3.0)
    assert table.get(pickup("nobody").player) is None


def imported_league(mates, name="Home"):
    use()
    headers = key_headers()
    league = client.post("/leagues", headers=headers, json={"name": name, "roster": ["mine"]}).json()
    app.dependency_overrides[get_league_store]().import_league(
        owner_for(headers["X-Profile-Key"]), league["id"], name, None, ["mine"], {},
        LeagueImport(provider="sleeper", league_id="1", season=2026, team_id="me", team_name="Me",
                     league_name=name, synced="2026-01-01T00:00:00Z"), mates)
    return headers, league["id"]


def test_endpoint_gives_tiers_the_order_and_claim_odds():
    headers, league = imported_league([mate("me", 2, ["mine"], mine=True), mate("a", 1, ["bench1"]), mate("b", 3)])
    app.dependency_overrides[get_ownership] = lambda: OwnershipTable({2: Ownership(60, 5)})  # "backup"
    body = client.get("/waivers", headers=headers, params={"league": league}).json()
    assert body["waiver_order"] == {"position": 2, "teams": 3} and body["synced"] == "2026-01-01T00:00:00Z"
    by_id = {c["player"]["id"]: c for c in body["candidates"]}
    assert by_id["backup"]["claim"] == {"chance": 0.65, "teams_ahead": 1, "rivals": ["Team a"]}
    tiers = [c["tier"] for c in body["candidates"]]
    assert tiers[0] == 1 and tiers == sorted(tiers)
    # Looking at one position, or asking for fewer, changes neither the odds nor the tiers.
    wrs = client.get("/waivers", headers=headers, params={"league": league, "position": "WR", "limit": 2}).json()
    assert [(c["claim"], c["tier"]) for c in wrs["candidates"]] == [(c["claim"], c["tier"]) for c in body["candidates"][:2]]
    week = client.get("/waivers", headers=headers, params={"league": league, "horizon": "week"}).json()
    assert all(c["claim"] for c in week["candidates"])


def test_endpoint_with_first_claim_or_no_order():
    headers, league = imported_league([mate("me", 1, ["mine"], mine=True), mate("a", 2)])
    body = client.get("/waivers", headers=headers, params={"league": league}).json()
    assert all(c["claim"] == {"chance": 1.0, "teams_ahead": 0, "rivals": []} for c in body["candidates"])
    headers, league = imported_league([mate("me", None, ["mine"], mine=True), mate("a", None)])
    body = client.get("/waivers", headers=headers, params={"league": league}).json()
    assert body["waiver_order"] is None and all(c["claim"] is None for c in body["candidates"])
    assert any("no waiver order" in w for w in body["warnings"])


def test_a_position_view_does_not_make_an_unwanted_player_everyones_first_choice(monkeypatch):
    # Players scored only in the position view are past everyone's targets, not their favorite.
    from app.services import waivers

    headers, league = imported_league([mate("me", 2, ["mine"], mine=True), mate("a", 1)])
    monkeypatch.setattr(waivers, "claim_odds", lambda *_: {})
    body = client.get("/waivers", headers=headers, params={"league": league, "position": "WR"}).json()
    assert all(c["claim"] == {"chance": MAX_CHANCE, "teams_ahead": 1, "rivals": []} for c in body["candidates"])
