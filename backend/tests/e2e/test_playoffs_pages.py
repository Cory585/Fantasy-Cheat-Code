"""Fantasy playoff weeks: set on My team, shown on Tier lists and the Defenses page."""

import re

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_matchups
from app.main import app
from app.models.player import Position
from app.services.matchups import Game, MatchupData
from tests.e2e.test_team_page import saved

pytestmark = pytest.mark.e2e

TEAMS = ["MIN", "CIN", "MIA", "KC", "BUF", "SF", "ATL", "DET", "BAL", "LV", "DAL", "PIT"]
# MIN's defense allows the most to every position, PIT's the least.
FACTORS = {pos: {team: round(1.3 - 0.05 * i, 2) for i, team in enumerate(TEAMS)} for pos in Position}


@pytest.fixture
def playoff_schedule():
    games = {team: {} for team in TEAMS}
    for week in range(14, 19):
        for i in range(6):
            a, b = TEAMS[i], TEAMS[11 - i]
            games[a][week] = Game(week, b, True, False)
            games[b][week] = Game(week, a, False, False)
    del games["CIN"][16]  # a playoff bye
    del games["DAL"][16]
    data = MatchupData(season=2026, schedule=games, defense_factors=FACTORS)
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2026, "weeks": [10, 18]})


def test_playoff_weeks_save_with_the_league(page):
    page.goto("/team/")
    select = page.locator("#playoff-weeks")
    expect(select).to_be_enabled()
    expect(select).to_have_value("15-17")
    page.fill("#team-name-input", "Playoff Push")
    expect(page.locator("#save-status")).to_have_text("Saved.")
    select.select_option("14-16")
    expect(page.locator("#save-status")).to_have_text("Playoff weeks set to 14–16.")
    assert saved(page)["settings"]["playoff_weeks"] == [14, 16]
    # Other edits keep the setting.
    page.fill("#team-name-input", "Playoff Push 2")
    expect(page.locator("#save-status")).to_have_text("Saved.")
    assert saved(page)["settings"]["playoff_weeks"] == [14, 16]
    page.reload()
    expect(page.locator("#playoff-weeks")).to_have_value("14-16")
    assert page.problems.errors == []


def test_tiers_show_playoff_matchups_for_the_leagues_weeks(page, playoff_schedule):
    page.goto("/team/")
    page.evaluate("""async () => {
        await window.LeagueStore.create({name: "Home", roster: [], settings: {playoff_weeks: [14, 16]}});
    }""")
    page.goto("/tiers/?pos=WR")
    expect(page.locator(".tier-row").first).to_be_visible()
    on = page.locator('#tier-playoffs button[data-playoffs="on"]')
    expect(on).to_have_text("Weeks 14–16")
    expect(page.locator(".tier-playoffs")).to_have_count(0)
    on.click()
    expect(page).to_have_url(re.compile(r"po=14-16"))
    expect(on).to_have_attribute("aria-pressed", "true")
    wr1 = page.locator(".tier-player", has_text="Sample WR One")  # MIN plays PIT, the stingiest
    chips = wr1.locator(".tier-playoffs .chip")
    expect(chips).to_have_count(3)
    expect(chips.first).to_have_text("W14 vs PIT")
    expect(chips.first).to_have_class(re.compile("chip-hard"))
    wr2 = page.locator(".tier-player", has_text="Sample WR Two")  # CIN: bye in week 16
    expect(wr2.locator(".tier-playoffs .chip").nth(2)).to_have_text("W16 bye")

    # The setting is in the link, so a shared list opens the same way.
    page.reload()
    expect(page.locator(".tier-playoffs").first).to_be_visible()
    page.click('#tier-playoffs button[data-playoffs="off"]')
    expect(page.locator(".tier-playoffs")).to_have_count(0)
    assert "po=" not in page.url
    assert page.problems.errors == []


def test_finder_lists_the_playoff_tags(page, playoff_schedule):
    page.goto("/finder/")
    expect(page.get_by_role("button", name=re.compile("Easy playoff schedule"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Tough playoff schedule"))).to_be_visible()
