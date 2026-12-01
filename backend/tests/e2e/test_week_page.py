import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def seed(page, roster):
    page.goto("/404.html")
    page.evaluate("(r) => localStorage.setItem('fcc.team.v1', JSON.stringify({name: 'Work league', roster: r}))", roster)


def test_without_a_team_it_explains_setup(page):
    page.goto("/week/")
    expect(page.locator(".week-setup")).to_contain_text("Save your roster once")
    expect(page.locator(".week-setup a")).to_have_attribute("href", "/team/")
    assert not page.problems.errors


def test_checklist_sections_and_changes_on_the_next_visit(page):
    seed(page, ["qb1", "rb1", "rb2", "wr1", "wr2", "te1"])
    page.goto("/week/")
    headings = page.locator(".week-section h2")
    expect(headings).to_have_text(["Needs attention", "Changed since your last visit", "Closest calls", "Flagged players"])
    # The sample roster has no kicker or defense: those spots need filling.
    expect(page.locator(".week-section").first).to_contain_text("Nobody on your roster fits your K spot")
    expect(page.locator(".week-section").nth(1)).to_contain_text("show here from your next visit")
    expect(page.locator(".week-section").nth(3)).to_contain_text("Flag waiver targets")

    # Next visit, nothing changed.
    page.reload()
    expect(page.locator(".week-section").nth(1)).to_contain_text("Your best lineup hasn't changed")
    assert not page.problems.errors


def test_print_hides_the_controls(page):
    seed(page, ["qb1", "rb1"])
    page.goto("/week/")
    expect(page.locator(".week-section").first).to_be_visible()
    page.emulate_media(media="print")
    expect(page.locator(".site-nav")).to_be_hidden()
    expect(page.locator("#week-print")).to_be_hidden()


def test_a_risky_starter_with_no_healthy_backup_points_to_the_finder(page):
    seed(page, ["qb1", "rb3", "wr1"])  # rb3 is Questionable, and no other RB is on the roster
    page.goto("/week/")
    alert = page.locator(".week-item", has_text="Sample RB Three")
    expect(alert).to_contain_text("is questionable. Nobody healthy on your bench can fill the spot.")
    expect(alert.locator("a.btn")).to_have_attribute("href", "/finder/?pos=RB")


def test_flagged_section_doesnt_claim_all_clear_without_the_injury_report(page):
    seed(page, ["qb1", "rb1"])
    page.goto("/week/")
    expect(page.locator(".week-section").first).to_be_visible()
    page.evaluate("LeagueStore.flags.add('wr2')")
    page.route("**/injuries", lambda route: route.abort())
    page.reload()
    expect(page.locator(".week-section").nth(3)).to_contain_text("Couldn't load the injury report")
    expect(page.locator(".week-section").nth(3)).not_to_contain_text("is injured or trending")


def test_an_empty_league_clears_the_last_leagues_status(page):
    seed(page, ["qb1", "rb1"])
    page.goto("/week/")
    expect(page.locator("#week-status")).to_contain_text("Work league")
    page.evaluate("LeagueStore.create({name: 'Empty', roster: []})")
    page.reload()
    page.select_option("#week-league-select", label="Empty")
    expect(page.locator(".week-setup")).to_contain_text("Empty has no players yet")
    expect(page.locator("#week-status")).to_have_text("")


def test_failed_flags_dont_ask_you_to_flag_players(page):
    seed(page, ["qb1", "rb1"])
    page.route("**/flags", lambda route: route.fulfill(status=503, json={"detail": "down", "code": "leagues_unavailable"}))
    page.goto("/week/")
    flagged = page.locator(".week-section").nth(3)
    expect(flagged).to_contain_text("Couldn't load your flagged players")
    expect(flagged).not_to_contain_text("Flag waiver targets")
