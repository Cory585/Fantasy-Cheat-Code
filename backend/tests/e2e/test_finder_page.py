import re

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_stat_tags
from app.main import app
from app.models.tags import PlayerTag
from tests.e2e.conftest import XSS_NAME

pytestmark = pytest.mark.e2e

TAGS = {
    "wr1": [PlayerTag(key="slot", detail="38% of targets between the numbers, 7.2-yard average depth"),
            PlayerTag(key="high_target_share", detail="26% of team targets")],
    "wr2": [PlayerTag(key="outside", detail="88% of targets outside the numbers, 12.4-yard average depth"),
            PlayerTag(key="high_target_share", detail="23% of team targets")],
    "wr3": [PlayerTag(key="slot", detail="30% of targets between the numbers, 9.0-yard average depth")],
    "rb1": [PlayerTag(key="workhorse", detail="68% of team carries")],
    "9221": [PlayerTag(key="pass_catching_back", detail="5.1 targets a game")],
    "666": [PlayerTag(key="slot", detail="40% inside")],
}


@pytest.fixture(autouse=True)
def fake_tags():
    app.dependency_overrides[get_stat_tags] = lambda: (TAGS, 2026)
    yield


def names(page):
    return page.locator(".finder-item .ss-chip-name").all_inner_texts()


def test_tags_filter_players(page):
    page.goto("/finder/")
    expect(page.locator("#finder-status")).to_contain_text("2026 season")
    page.click('#finder-pos button[data-pos="WR"]')
    expect(page.locator('button[data-tag="workhorse"]')).to_have_count(0)  # not a WR tag
    slot = page.locator('button[data-tag="slot"]')
    expect(slot.locator(".tag-chip-count")).to_have_text("3")
    slot.click()
    expect(slot).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".finder-item")).to_have_count(3)
    assert set(names(page)) == {"Sample WR One", "Sample WR Three", XSS_NAME}
    expect(page).to_have_url(re.compile(r"tag=slot&pos=WR"))
    # Two tags: everyone must have both, or either with Any.
    page.click('button[data-tag="high_target_share"]')
    expect(page.locator(".finder-item")).to_have_count(1)
    expect(page.locator(".finder-item")).to_contain_text("Sample WR One")
    page.click('#finder-match button[data-match="any"]')
    expect(page.locator(".finder-item")).to_have_count(4)
    assert page.evaluate("window.__pwned") is None
    assert page.problems.errors == []


def test_links_reopen_a_search(page):
    page.goto("/finder/?tag=outside")
    expect(page.locator(".finder-item")).to_have_count(1)
    pill = page.locator(".finder-item .tag-pill", has_text="Outside receiver")
    expect(pill).to_have_class(re.compile("is-on"))
    expect(pill).to_have_attribute("title", re.compile("12.4-yard"))


def test_name_filter_and_clear(page):
    page.goto("/finder/?tag=slot")
    page.fill("#finder-q", "three")
    expect(page.locator(".finder-item")).to_have_count(1)
    page.fill("#finder-q", "")
    page.click("#finder-clear")
    expect(page.locator('button[data-tag="slot"]')).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#results-note")).to_contain_text("for all players")


def test_profile_shows_tags_that_link_to_the_finder(page):
    page.goto("/player/?id=9221")
    link = page.locator("#profile-tags a")
    expect(link).to_have_text("Pass-catching back")
    expect(link).to_have_attribute("href", "/finder/?tag=pass_catching_back&pos=RB")
    link.click()
    expect(page.locator(".finder-item")).to_contain_text("Jahmyr Gibbs")


def test_finder_fits_a_phone(page):
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto("/finder/?tag=slot")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


# ---------- Saved searches ----------

def save_search(page, name=None):
    page.click("#saved-searches .saved-searches-save > button")
    field = page.locator("#saved-search-name")
    if name is not None:
        field.fill(name)
    page.locator(".saved-searches-save form button[type=submit]").click()
    expect(page.locator(".saved-searches-status")).to_contain_text("Saved")


def saved(page):
    return page.locator("#saved-searches .saved-search")


def test_save_reopen_rename_and_delete_a_search(page):
    page.goto("/finder/?tag=slot&pos=WR&match=any&q=sample")
    expect(page.locator(".finder-item")).to_have_count(2)
    expect(saved(page)).to_have_count(0)
    expect(page.locator("#saved-searches")).to_contain_text("No saved searches yet")
    page.click("#saved-searches .saved-searches-save > button")
    expect(page.locator("#saved-search-name")).to_have_value("WR Slot receiver sample")  # named from the filters
    page.locator("#saved-search-name").fill("Slot guys")
    page.locator(".saved-searches-save form button[type=submit]").click()

    item = saved(page).first
    expect(item.locator(".saved-search-name")).to_have_text("Slot guys")
    expect(item.locator(".saved-search-name")).to_have_attribute("aria-current", "true")
    expect(item).to_contain_text("2 matches now")

    # Reopening restores the exact finder state, on another visit too.
    page.goto("/finder/")
    expect(saved(page).first.locator(".saved-search-name")).not_to_have_attribute("aria-current", "true")
    saved(page).first.locator(".saved-search-name").click()
    expect(page).to_have_url(re.compile(r"/finder/\?tag=slot&pos=WR&match=any&q=sample$"))
    expect(page.locator("#finder-q")).to_have_value("sample")
    expect(page.locator('#finder-match button[data-match="any"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".finder-item")).to_have_count(2)

    saved(page).first.locator("button", has_text="Rename").click()
    rename = saved(page).first.locator("input")
    expect(rename).to_be_focused()
    rename.fill("  Slot   receivers ")
    rename.press("Enter")
    expect(saved(page).first.locator(".saved-search-name")).to_have_text("Slot receivers")
    expect(saved(page).first.locator(".saved-search-name")).to_be_focused()

    saved(page).first.locator("button", has_text="Delete").click()
    expect(saved(page)).to_have_count(0)
    page.reload()
    expect(page.locator("#saved-searches")).to_contain_text("No saved searches yet")
    assert page.problems.errors == []


def test_new_players_since_saved_and_mark_seen(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    save_search(page)
    expect(saved(page).first).not_to_contain_text("new since saved")

    more = dict(TAGS, wr2=[PlayerTag(key="slot", detail="31% inside")])
    app.dependency_overrides[get_stat_tags] = lambda: (more, 2026)
    page.reload()
    item = saved(page).first
    expect(item).to_contain_text("4 matches now")
    expect(item.locator(".saved-search-new")).to_have_text("1 new since saved")
    item.locator("button", has_text="Mark seen").click()
    expect(item).not_to_contain_text("new since saved")
    page.reload()
    expect(saved(page).first).not_to_contain_text("new since saved")


def test_a_saved_search_name_is_text(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    save_search(page, '<img src=x onerror="window.__pwned=1">')
    expect(saved(page).first.locator(".saved-search-name img")).to_have_count(0)
    assert page.evaluate("window.__pwned") is None


def test_saved_searches_show_on_the_flagged_page(page):
    page.goto("/finder/?tag=outside")
    expect(page.locator(".finder-item")).to_have_count(1)
    save_search(page, "Deep threats")
    page.goto("/flagged/")
    item = saved(page).first
    expect(item.locator(".saved-search-name")).to_have_attribute("href", "/finder/?tag=outside")
    expect(item).to_contain_text("1 match now")
    expect(item.locator("button")).to_have_count(0)  # edited in the finder, not here


def test_saving_stops_at_the_limit(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    key = page.evaluate("window.LeagueStore.profileKey()")
    for i in range(20):
        resp = page.request.post("/searches", headers={"X-Profile-Key": key},
                                 data={"name": f"s{i}", "filters": {"tags": ["slot"]}, "players": []})
        assert resp.status == 201
    page.reload()
    expect(saved(page)).to_have_count(20)
    expect(page.locator("#saved-searches .saved-searches-save > button")).to_be_disabled()


def test_another_tabs_delete_shows_once_a_rename_closes(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    save_search(page, "Slot guys")
    saved(page).first.locator("button", has_text="Rename").click()

    other = page.context.new_page()
    other.goto("/finder/")
    saved(other).first.locator("button", has_text="Delete").click()
    expect(saved(other)).to_have_count(0)
    other.close()

    page.wait_for_timeout(300)
    expect(saved(page).first.locator("input")).to_be_visible()  # the open rename is left alone
    saved(page).first.locator("input").press("Escape")
    expect(saved(page)).to_have_count(0)


def test_a_rename_of_a_search_deleted_elsewhere_drops_it(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    save_search(page, "Slot guys")
    key = page.evaluate("window.LeagueStore.profileKey()")
    search_id = saved(page).first.get_attribute("data-search")
    saved(page).first.locator("button", has_text="Rename").click()
    page.request.delete(f"/searches/{search_id}", headers={"X-Profile-Key": key})  # no other tab to tell us
    saved(page).first.locator("input").fill("New name")
    saved(page).first.locator("input").press("Enter")
    expect(page.locator(".saved-searches-status")).to_contain_text("isn't saved on this profile")
    expect(saved(page)).to_have_count(0)


def test_focus_after_mark_seen_and_delete(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    save_search(page, "First")
    save_search(page, "Second")
    app.dependency_overrides[get_stat_tags] = lambda: (dict(TAGS, wr2=[PlayerTag(key="slot", detail="x")]), 2026)
    page.reload()
    first = saved(page).first
    first.locator("button", has_text="Mark seen").click()
    expect(first.locator(".saved-search-name")).to_be_focused()

    first.locator("button", has_text="Delete").click()
    expect(saved(page)).to_have_count(1)
    expect(saved(page).first.locator(".saved-search-name")).to_have_text("Second")
    expect(saved(page).first.locator(".saved-search-name")).to_be_focused()  # the next one
    saved(page).first.locator("button", has_text="Delete").click()
    expect(page.locator("#saved-searches > .saved-searches-save > button")).to_be_focused()


def test_a_capped_snapshot_doesnt_claim_new_players(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    key = page.evaluate("window.LeagueStore.profileKey()")
    # A search whose saved players hit the 1,000 cap can't tell who's new.
    page.request.post("/searches", headers={"X-Profile-Key": key},
                      data={"name": "Broad", "filters": {"tags": ["slot"]}, "players": [f"x{i}" for i in range(1000)]})
    page.reload()
    expect(saved(page).first).to_contain_text("3 matches now")
    expect(saved(page).first).not_to_contain_text("new since saved")


def test_the_limit_is_written_out(page):
    page.goto("/finder/?tag=slot")
    expect(page.locator(".finder-item")).to_have_count(3)
    key = page.evaluate("window.LeagueStore.profileKey()")
    for i in range(20):
        page.request.post("/searches", headers={"X-Profile-Key": key},
                          data={"name": f"s{i}", "filters": {"tags": ["slot"]}, "players": []})
    page.reload()
    expect(page.locator(".saved-searches-limit")).to_have_text(
        "You've saved 20 searches, the most a profile can hold. Delete one to save another.")
