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
