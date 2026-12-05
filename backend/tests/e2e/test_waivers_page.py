"""The waiver wire page: pickups, filters, the drop, flags, and the nav."""

import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def make_league(page, roster, slots=None):
    page.goto("/team/")
    page.evaluate("""async ([roster, slots]) => {
        await window.LeagueStore.create({name: "Home", roster, ...(slots ? {slots} : {})});
    }""", [roster, slots])


def test_pickups_leave_out_rostered_players_and_suggest_a_drop(page):
    slots = {"QB": 1, "RB": 1, "WR": 1, "TE": 0, "FLEX": 0, "SUPERFLEX": 0, "K": 0, "DST": 0}
    make_league(page, ["qb1", "rb1", "wr1", "wr2", "wr3"], slots)
    page.goto("/waivers/")
    rows = page.locator("#waiver-list .waiver-item")
    expect(rows.first).to_be_visible()
    ids = rows.evaluate_all("rows => rows.map(r => r.dataset.player)")
    assert not {"qb1", "rb1", "wr1", "wr2", "wr3"} & set(ids)
    expect(rows.first.locator(".waiver-rank")).to_have_text("1")
    expect(page.locator("#pickups-note")).to_contain_text("5 rostered players from your leagues left out.")
    # wr2 and wr3 sit; wr3 has less value, and wr2 alone covers wr1's week-6 bye.
    expect(page.locator("#waiver-drop")).to_be_visible()
    expect(page.locator("#drop-heading")).to_have_text("Drop to make room in Home")
    expect(page.locator("#waiver-drop")).to_contain_text("Sample WR Three")
    expect(page.locator('.nav-links a[aria-current="page"]')).to_have_attribute("href", "/waivers/")
    assert not page.problems.errors


def test_position_horizon_and_flagged_filters(page):
    page.goto("/waivers/")
    rows = page.locator("#waiver-list .waiver-item")
    expect(rows.first).to_be_visible()
    page.click('#waiver-pos button[data-pos="RB"]')
    expect(page).to_have_url(re.compile(r"pos=RB"))
    expect(page.locator("#waiver-list .waiver-item:not(.pos-RB)")).to_have_count(0)
    expect(rows.first).to_be_visible()

    page.click('#waiver-horizon button[data-horizon="week"]')
    expect(page).to_have_url(re.compile(r"h=week"))
    expect(page.locator("#waiver-status")).to_contain_text("for week")
    expect(rows.first.locator(".waiver-projection")).to_contain_text("pts this week")
    expect(rows.first.locator(".waiver-score")).to_contain_text("vs replacement")

    # Flag the top pickup, then show only flagged ones.
    first = rows.first.get_attribute("data-player")
    rows.first.locator(".flag-toggle").click()
    expect(rows.first.locator(".flag-toggle")).to_have_attribute("aria-pressed", "true")
    page.click('#waiver-show button[data-show="flagged"]')
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-player", first)

    # Unflagging the only flagged row removes it; focus moves to the list's heading.
    rows.first.locator(".flag-toggle").click()
    expect(page.locator("#waiver-list .roster-empty")).to_be_visible()
    expect(page.locator("#pickups-heading")).to_be_focused()
    expect(rows).to_have_count(0)

    # The filters are in the link.
    page.reload()
    expect(page.locator('#waiver-pos button[data-pos="RB"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('#waiver-show button[data-show="flagged"]')).to_have_attribute("aria-pressed", "true")
    assert not page.problems.errors


def test_a_failed_request_offers_try_again(page):
    page.route("**/waivers?*", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body='{"detail": "Something went wrong on the server. Try again in a moment.", "code": "internal_error"}'))
    page.goto("/waivers/")
    expect(page.locator("#waiver-list")).to_contain_text("Something went wrong on the server")
    page.unroute("**/waivers?*")
    page.locator("#waiver-list").get_by_role("button", name="Try again").click()
    expect(page.locator("#waiver-list .waiver-item").first).to_be_visible()


def test_failed_leagues_are_explained_and_a_failed_load_hides_the_old_drop(page):
    slots = {"QB": 1, "RB": 1, "WR": 1, "TE": 0, "FLEX": 0, "SUPERFLEX": 0, "K": 0, "DST": 0}
    make_league(page, ["qb1", "rb1", "wr1", "wr2", "wr3"], slots)
    page.goto("/waivers/")
    expect(page.locator("#waiver-drop")).to_be_visible()
    page.route("**/waivers?*", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body='{"detail": "Something went wrong on the server. Try again in a moment.", "code": "internal_error"}'))
    page.click('#waiver-pos button[data-pos="TE"]')
    expect(page.locator("#waiver-list")).to_contain_text("Something went wrong")
    expect(page.locator("#waiver-drop")).to_be_hidden()
    page.click('#waiver-show button[data-show="flagged"]')  # doesn't bring the old list back
    expect(page.locator("#waiver-list")).to_contain_text("Something went wrong")

    page.unroute("**/waivers?*")
    page.route("**/leagues", lambda route: route.fulfill(
        status=503, content_type="application/json", body='{"detail": "down", "code": "leagues_unavailable"}'))
    page.goto("/waivers/")
    expect(page.locator("#pickups-note")).to_contain_text("Your leagues couldn't be loaded")
