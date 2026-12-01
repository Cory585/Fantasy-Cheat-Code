"""Weather, dome, and Vegas total on Start/sit and Tier lists, and the week's Game environment."""

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_matchups, get_player_repository
from app.data.repository import InMemoryPlayerRepository
from app.main import app
from app.models.player import Position
from app.services.game_environment import Forecast
from app.services.matchups import Game, MatchupData
from tests.e2e.conftest import PLAYERS

pytestmark = pytest.mark.e2e

WEEK = 4
FETCHED = "2026-09-26T15:00:00+00:00"


def game(opponent, home, total, favored_by, roof=None):
    return {WEEK: Game(WEEK, opponent, home, False, total=total, favored_by=favored_by, roof=roof)}


@pytest.fixture(autouse=True)
def conditions():
    # wr1 plays for MIN (at home, windy), wr2 for CIN (in a dome), wr3 for MIA (no forecast).
    data = MatchupData(
        season=2026,
        schedule={"MIN": game("CHI", True, 41.5, 3.0), "CHI": game("MIN", False, 41.5, -3.0),
                  "CIN": game("DET", False, 52.5, -1.5, roof="dome"), "DET": game("CIN", True, 52.5, 1.5, roof="dome"),
                  "MIA": game("NYJ", True, 44.0, 6.0), "NYJ": game("MIA", False, 44.0, -6.0)},
        forecasts={team: {WEEK: Forecast(False, 45.0, 22.0, 20.0, FETCHED)} for team in ("MIN", "CHI")},
    )
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2026, "weeks": [1, 18]})
    yield


def test_badges_and_total_on_start_sit_cards(page):
    page.goto(f"/start-sit/?p=wr1,wr2,wr3&week={WEEK}")
    expect(page.locator(".ss-card")).to_have_count(3)
    windy = page.locator(".ss-card", has_text="Sample WR One")
    expect(windy.locator(".player-meta")).to_contain_text("vs CHI · O/U 41.5")
    badge = windy.locator(".game-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_contain_text("Wind 22 mph")
    expect(badge).to_have_attribute("title", "Winds of 15+ mph cut passing and kicking.")
    expect(badge.locator("svg")).to_have_count(1)  # a drawn icon, with the text beside it
    expect(page.locator(".ss-card", has_text="Sample WR Two").locator(".game-badge")).to_have_text(
        "Dome: Played indoors, so weather doesn't affect it.")
    expect(page.locator(".ss-card", has_text="Sample WR Three").locator(".game-badge")).to_have_count(0)
    assert not page.problems.errors


def test_game_environment_section(page):
    page.goto(f"/start-sit/?p=wr1,wr2&week={WEEK}")
    section = page.locator("#ss-environment")
    expect(section).to_be_visible()
    expect(section.locator("h2")).to_have_text(f"Game environment, week {WEEK}")
    expect(section).to_contain_text("forecast as of")
    totals = section.locator(".ss-env-total .ss-env-teams")
    expect(totals).to_have_text(["CIN at DET", "NYJ at MIA", "CHI at MIN"])  # highest total first
    weather = section.locator(".ss-env-weather .ss-env-game")
    expect(weather).to_have_count(1)
    expect(weather).to_contain_text("CHI at MIN")
    expect(weather).to_contain_text("Wind 22 mph")
    expect(section.locator(".ss-env-total .ss-env-game").first).to_contain_text("DET by 1.5")


def test_no_section_or_badges_without_collected_data(page):
    app.dependency_overrides[get_matchups] = lambda: (MatchupData(), {})
    page.goto("/start-sit/?p=wr1,wr2&week=4")
    expect(page.locator(".ss-card")).to_have_count(2)
    page.wait_for_load_state("networkidle")
    expect(page.locator("#ss-environment")).to_be_hidden()
    expect(page.locator(".game-badge")).to_have_count(0)
    assert not page.problems.errors


def test_badges_on_the_lineup_view(page):
    page.goto("/team/")
    page.evaluate("""async () => {
        await window.LeagueStore.create({name: "Home", slots: {QB: 0, RB: 0, WR: 1, TE: 0, FLEX: 0, K: 0, DST: 0},
                                         roster: ["wr1", "wr3"]});
    }""")
    page.goto(f"/start-sit/?mode=lineup&week={WEEK}")
    spot = page.locator(".ss-spot", has_text="Sample WR One")
    expect(spot.locator(".game-badge")).to_contain_text("Wind 22 mph")


def test_week_tiers_show_the_game_and_badges(page):
    # The week view needs weekly projections, which the sample players don't have.
    projected = [p.model_copy(update={"weekly_projections": {WEEK: {"sleeper": 12.0 - i}}})
                 for i, p in enumerate(PLAYERS) if p.position == Position.WR]
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(projected)
    page.goto("/tiers/?pos=WR&h=week")  # the current week: the first with games to play (4)
    card = page.locator(".tier-player", has_text="Sample WR Two")
    expect(card.locator(".tier-player-meta")).to_contain_text("at DET · O/U 52.5")
    expect(card.locator(".game-badge")).to_contain_text("Dome")
    page.goto("/tiers/?pos=WR&h=ros")  # rest of season: no single game
    expect(page.locator(".tier-player").first).to_be_visible()
    expect(page.locator(".game-badge")).to_have_count(0)


def test_badges_fit_a_phone(page):
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(f"/start-sit/?p=wr1,wr2,wr3&week={WEEK}")
    expect(page.locator("#ss-environment")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
