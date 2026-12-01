"""The Compare players page."""

import re

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_usage_data
from app.main import app
from app.models.usage import PlayerUsage, UsageWeek
from tests.e2e.conftest import XSS_NAME

pytestmark = pytest.mark.e2e


class FakeUsage:
    """wr1 has a full season with a bye; wr2 missed week 2; everyone else has none."""

    WEEKS = {
        "wr1": [UsageWeek(week=1, status="played", snap_pct=0.8, target_share=0.25, points=15.0, red_zone_targets=2,
                          red_zone_carries=0),
                UsageWeek(week=2, status="bye"),
                UsageWeek(week=3, status="played", snap_pct=0.9, target_share=0.3, points=22.0, red_zone_targets=1,
                          red_zone_carries=0)],
        "wr2": [UsageWeek(week=1, status="played", snap_pct=0.6, target_share=0.15, points=9.0, red_zone_targets=0,
                          red_zone_carries=0),
                UsageWeek(week=2, status="missed", opponent="BAL"),
                UsageWeek(week=3, status="played", snap_pct=0.7, target_share=0.2, points=11.0, red_zone_targets=0,
                          red_zone_carries=0)],
    }

    def usage(self, player):
        weeks = self.WEEKS.get(player.id)
        return PlayerUsage(player_id=player.id, season=2026, available=weeks is not None, weeks=weeks or [])


@pytest.fixture(autouse=True)
def usage():
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage()


def cell(page, row, column):
    return page.locator(".compare-table tbody tr", has=page.locator(f'th:text-is("{row}")')).locator("td").nth(column)


def test_compare_from_the_url(page):
    page.goto("/compare/?p=wr1&p=wr2")
    expect(page.locator("#compare-chosen .ss-chip")).to_have_count(2)
    expect(page.locator(".compare-table thead th")).to_have_count(2)
    expect(cell(page, "Points per game, season", 0)).to_have_text("18.5 (2 games) Best")
    expect(cell(page, "Points per game, season", 1)).to_have_text("10.0 (2 games)")
    expect(cell(page, "Red-zone touches", 0).locator(".compare-best")).to_have_text("Best")  # in text, not only color
    expect(cell(page, "Injury status", 0)).to_have_text("Healthy")
    assert not page.problems.errors


def test_weekly_charts_share_a_scale_and_leave_gaps(page):
    page.goto("/compare/?p=wr1&p=wr2")
    measures = page.locator(".compare-measure h3")
    expect(measures).to_have_text(["Snap share", "Target share", "Fantasy points"])  # no carry share for receivers
    snaps = page.locator(".compare-measure").first.locator(".weekly-chart")
    expect(snaps).to_have_count(2)
    expect(snaps.nth(0).locator(".weekly-bar.is-bye .weekly-gap")).to_have_text("Bye")
    expect(snaps.nth(1).locator(".weekly-bar.is-missed .weekly-gap")).to_have_text("Out")
    expect(snaps.nth(1).locator(".weekly-bar.is-missed rect")).to_have_count(0)  # a gap, not a zero


def test_adding_players_by_search_updates_the_link(page):
    page.goto("/compare/")
    expect(page.locator("#compare-search")).to_be_enabled()
    expect(page.locator("#compare-result")).to_be_hidden()
    for count, name in enumerate(("Sample WR One", "Sample WR Two"), start=1):
        page.fill("#compare-search", name)
        page.locator("#compare-search").press("Enter")
        expect(page.locator("#compare-chosen .ss-chip")).to_have_count(count)
    expect(page.locator(".compare-table thead th")).to_have_count(2)
    expect(page).to_have_url(re.compile(r"\?p=wr1&p=wr2$"))
    page.locator("#compare-search").press("Escape")  # the search's list stays open after a pick
    page.locator("#compare-chosen .btn-remove").first.click()
    expect(page.locator("#compare-result")).to_be_hidden()  # one player: nothing to compare
    expect(page).to_have_url(re.compile(r"\?p=wr2$"))


def test_a_fifth_player_is_refused_with_a_message(page):
    page.goto("/compare/?p=wr1&p=wr2&p=wr3&p=rb1")
    expect(page.locator(".compare-table thead th")).to_have_count(4)
    page.fill("#compare-search", "Sample TE")
    expect(page.locator("#compare-results")).to_contain_text("You can compare up to 4 players")
    page.goto("/compare/?p=wr1&p=wr2&p=wr3&p=rb1&p=te1")
    expect(page.locator("#compare-error")).to_have_text("You can compare up to 4 players, so only the first 4 are shown.")
    expect(page.locator(".compare-table thead th")).to_have_count(4)


def test_names_are_text(page):
    page.goto("/compare/?p=666&p=wr1")
    expect(page.locator(".compare-table thead .ss-chip-name").first).to_have_text(XSS_NAME)
    assert page.evaluate("window.__pwned") is None


def test_compare_links_from_the_finder_and_profiles(page):
    page.goto("/player/?id=9221")
    link = page.locator(".profile-compare a")
    expect(link).to_have_attribute("href", "/compare/?p=9221")
    link.click()
    expect(page.locator("#compare-chosen .ss-chip")).to_have_count(1)
    expect(page.locator("#compare-chosen")).to_contain_text("Jahmyr Gibbs")


def test_compare_fits_a_phone(page):
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto("/compare/?p=wr1&p=wr2&p=wr3")
    expect(page.locator(".compare-table")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_charts_say_what_they_show_and_the_change_is_announced(page):
    page.goto("/compare/?p=wr1&p=wr2")
    first = page.locator(".compare-measure").first.locator(".weekly-chart").first
    expect(first).to_have_attribute("aria-label", re.compile(r"^Sample WR One, snap share by week: "))
    expect(page.locator("#compare-status")).to_have_text("Comparing Sample WR One, Sample WR Two.")


def test_removing_a_player_returns_focus_to_the_search(page):
    page.goto("/compare/?p=wr1&p=wr2&p=wr3")
    expect(page.locator(".compare-table thead th")).to_have_count(3)
    page.locator("#compare-chosen .btn-remove").first.click()
    expect(page.locator("#compare-search")).to_be_focused()
    expect(page.locator(".compare-table thead th")).to_have_count(2)


def test_compare_links_from_tiers_and_the_finder(page):
    page.goto("/tiers/?pos=WR&h=ros")
    link = page.locator(".tier-actions a", has_text="Compare").first
    expect(link).to_have_attribute("href", re.compile(r"^/compare/\?p=wr\d$"))
    page.goto("/finder/?pos=WR")
    expect(page.locator(".finder-compare").first).to_have_attribute("href", re.compile(r"^/compare/\?p="))


def test_long_seasons_keep_their_chart_text_readable(page):
    long = [UsageWeek(week=w, status="played", snap_pct=0.5, target_share=0.2, points=10.0) for w in range(1, 18)]
    FakeUsage.WEEKS["wr3"] = long
    try:
        page.goto("/compare/?p=wr3&p=wr1")
        label = page.locator(".compare-measure").first.locator(".weekly-chart").first.locator(".weekly-week").first
        expect(label).to_be_visible()
        assert label.evaluate("e => e.getBoundingClientRect().height") >= 8  # px on screen, not viewBox units
    finally:
        del FakeUsage.WEEKS["wr3"]
