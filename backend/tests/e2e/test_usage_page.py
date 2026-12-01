"""The Usage section on player profiles."""

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_usage_data
from app.main import app
from app.models.usage import PlayerUsage, UsageWeek

pytestmark = pytest.mark.e2e


def weeks():
    return [
        UsageWeek(week=1, status="played", opponent="NO", snap_pct=0.52, targets=3, target_share=0.1, carries=15,
                  carry_share=0.6, red_zone_targets=0, red_zone_carries=2, points=14.0),
        UsageWeek(week=2, status="played", opponent="BUF", snap_pct=0.61, targets=4, target_share=0.12, carries=17,
                  carry_share=0.65, red_zone_targets=1, red_zone_carries=3, points=21.5),
        UsageWeek(week=3, status="missed", opponent="NYJ"),
        UsageWeek(week=4, status="bye"),
        UsageWeek(week=5, status="played", opponent="CAR", snap_pct=0.78, targets=6, target_share=0.2, carries=20,
                  carry_share=0.7, red_zone_targets=None, red_zone_carries=None, points=30.2),
    ]


class FakeUsage:
    def __init__(self, available=True):
        self.available = available

    def usage(self, player):
        if not self.available or player.id != "9221":
            return PlayerUsage(player_id=player.id, season=2026, available=False)
        return PlayerUsage(player_id=player.id, season=2026, available=True, weeks=weeks(),
                           callouts=["Snap share up 2 games in a row (52% → 78%)."])


def test_usage_section_on_a_profile(page):
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage()
    page.goto("/player/?id=9221")
    section = page.locator("#usage-section")
    expect(section).to_be_visible()
    expect(section.locator("h2")).to_have_text("Usage, 2026 season")
    expect(section.locator(".usage-callouts li")).to_have_text(["Snap share up 2 games in a row (52% → 78%)."])
    # A running back: snap share, target share, carry share, red-zone touches, and points.
    expect(section.locator(".weekly-figure figcaption")).to_have_text([
        "Snap share · latest 78%", "Target share · latest 20%", "Carry share · latest 70%",
        "Red-zone touches · latest 4", "Fantasy points · latest 30.2"])  # week 5 has none yet: week 2
    snaps = section.locator(".weekly-chart").first
    expect(snaps).to_have_attribute(
        "aria-label", "Snap share by week: week 1 52%, week 2 61%, week 3 out, week 4 bye, week 5 78%")
    # Missed and bye weeks are labelled gaps, not zero bars.
    expect(snaps.locator(".weekly-bar.is-missed rect")).to_have_count(0)
    expect(snaps.locator(".weekly-bar.is-missed .weekly-gap")).to_have_text("Out")
    expect(snaps.locator(".weekly-bar.is-bye .weekly-gap")).to_have_text("Bye")
    expect(snaps.locator("rect")).to_have_count(3)
    # Week 5 has no play-by-play yet: a gap marked "–", not 0.
    red_zone = section.locator(".weekly-chart").nth(3)
    expect(red_zone.locator(".weekly-bar").nth(4).locator(".weekly-gap")).to_have_text("–")
    assert not page.problems.errors


def test_usage_is_hidden_without_collected_data(page):
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage(available=False)
    page.goto("/player/?id=9221")
    expect(page.locator("#profile-name")).to_have_text("Jahmyr Gibbs")
    page.wait_for_load_state("networkidle")
    expect(page.locator("#usage-section")).to_be_hidden()


def test_usage_fits_a_phone(page):
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage()
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto("/player/?id=9221")
    expect(page.locator("#usage-section")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_a_failed_usage_request_leaves_the_rest_of_the_profile(page):
    app.dependency_overrides[get_usage_data] = lambda: FakeUsage()
    page.route("**/players/9221/usage", lambda route: route.fulfill(status=503, json={"detail": "down"}))
    page.goto("/player/?id=9221")
    expect(page.locator("#profile-name")).to_have_text("Jahmyr Gibbs")
    page.wait_for_load_state("networkidle")
    expect(page.locator("#usage-section")).to_be_hidden()
