"""Importing a team from Sleeper or ESPN on My team (with recorded provider answers: no network)."""

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_league_importer
from app.main import app
from tests.test_league_import import SLEEPER_ID, fixture, importer, sleeper_routes, status_error

pytestmark = pytest.mark.e2e


def use(sleeper=None, espn=None):
    reader, sleeper_client, espn_client = importer(sleeper, espn)
    app.dependency_overrides[get_league_importer] = lambda: reader
    return sleeper_client, espn_client


def league(page):
    return page.evaluate("""async () => {
        const r = await fetch('/leagues', {headers: {'X-Profile-Key': localStorage.getItem('fcc.profile.v1')}});
        return (await r.json()).leagues[0] || null;
    }""")


def test_importing_a_sleeper_team_fills_the_league_and_syncs_again(page):
    use(sleeper_routes())
    page.goto("/team/")
    expect(page.locator(".roster-empty")).to_be_visible()
    page.fill("#import-league", SLEEPER_ID)
    page.click("#import-find")
    expect(page.locator("#import-status")).to_have_text("Found Group Chat League, 4 teams. Pick yours.")
    expect(page.locator("#import-team")).to_be_focused()
    expect(page.locator("#import-team-label")).to_have_text("Your team in Group Chat League")
    page.select_option("#import-team", "2")
    page.click("#import-run")

    expect(page.locator("#import-status")).to_contain_text("Imported sam: 3 players, 1 left off (listed below).")
    expect(page.locator(".team-item")).to_have_count(3)
    expect(page.locator("#team-name-input")).to_have_value("Group Chat League")
    expect(page.locator('output[aria-label="SUPERFLEX spots"]')).to_have_text("1")
    expect(page.locator("#import-source")).to_contain_text("Imported from Sleeper: Group Chat League, as sam.")
    expect(page.locator("#import-unmatched-summary")).to_have_text("1 player was left off")
    expect(page.locator("#import-unmatched-list li")).to_have_text(["Sleeper player 9999"])
    expect(page.locator("#import-choose")).to_be_hidden()
    expect(page.locator("#import-sync")).to_be_focused()
    expect(page.locator("#team-name-input")).to_be_enabled()
    saved = league(page)
    assert saved["roster"] == ["qb1", "wr1", "dst1"] and saved["settings"]["scoring"] == "half_ppr"

    # A later edit keeps the imported settings (pages send every setting back with a save).
    page.fill("#team-name-input", "Chat")
    expect(page.locator("#save-status")).to_have_text("Saved.")
    after_edit = league(page)
    assert after_edit["name"] == "Chat" and after_edit["settings"]["scoring"] == "half_ppr"
    assert after_edit["imported"]["team_id"] == "2"

    # After a reload, it says where it came from, and syncs the same team again (keeping the rename).
    page.reload()
    expect(page.locator("#import-source")).to_contain_text("as sam")
    expect(page.locator("#import-league")).to_have_value(SLEEPER_ID)
    page.click("#import-sync")
    expect(page.locator("#import-status")).to_contain_text("Synced sam: 3 players")
    expect(page.locator("#team-name-input")).to_have_value("Chat")
    assert league(page)["version"] == after_edit["version"] + 1
    assert not page.problems.errors


def test_finding_sleeper_leagues_by_username(page):
    use({**sleeper_routes(), "/user/alex": {"user_id": "111"},
         "/user/111/leagues/nfl/2026": [{"league_id": SLEEPER_ID, "name": "Group Chat", "total_rosters": 4}],
         "/user/111/leagues/nfl/2025": [{"league_id": SLEEPER_ID, "name": "Group Chat", "total_rosters": 4}]})
    page.goto("/team/")
    page.fill("#import-username", "alex")
    page.click("#import-lookup")
    choice = page.locator("#import-leagues button")
    expect(choice).to_have_text("Group Chat, 4 teams")
    expect(choice).to_be_focused()
    choice.click()
    expect(page.locator("#import-league")).to_have_value(SLEEPER_ID)
    expect(page.locator("#import-team option")).to_have_count(4)

    page.fill("#import-username", "no one")
    page.click("#import-lookup")
    expect(page.locator("#import-status")).to_have_text("Enter your Sleeper username: letters, numbers, and underscores.")
    expect(page.locator("#import-username")).to_be_focused()


def test_a_private_espn_league_asks_for_cookies_and_never_keeps_them(page):
    _, espn = use(espn={"/leagues/777": status_error(401)})
    page.goto("/team/")
    page.select_option("#import-provider", "espn")
    expect(page.locator("#import-sleeper-user")).to_be_hidden()
    page.fill("#import-league", "777")
    page.click("#import-find")
    expect(page.locator("#import-status")).to_contain_text("ESPN says this league is private")
    expect(page.locator("#import-private")).to_have_attribute("open", "")
    expect(page.locator("#import-s2")).to_be_focused()

    # One cookie isn't enough.
    page.fill("#import-s2", "a" * 40)
    page.click("#import-find")
    expect(page.locator("#import-status")).to_have_text("Add both espn_s2 and SWID for a private league, or leave both empty.")

    espn.routes["/leagues/777"] = fixture("espn_league.json")
    page.fill("#import-swid", "{ABCDEF12-3456-7890-ABCD-EF1234567890}")
    page.click("#import-find")
    expect(page.locator("#import-team option")).to_have_count(2)
    page.click("#import-run")
    expect(page.locator("#import-status")).to_contain_text("Imported Team One: 1 player, 2 left off")
    # Matched by team: ESPN's id for a defense isn't ours. The QB has no ESPN id here.
    expect(page.locator(".team-item")).to_have_count(1)
    expect(page.locator("#import-unmatched-list li")).to_have_text(
        ["Sample QB One (QB, KC)", "Rookie Nobody (WR, WAS)"])
    expect(page.locator("#import-s2")).to_have_value("")  # forgotten once used
    assert all("Cookie" in (headers or {}) for _, _, headers in espn.calls[1:])
    assert "a" * 40 not in str(league(page))
    # The browser logs ESPN's refusal (a 403 from our API); nothing else went wrong.
    assert [e for e in page.problems.errors if "status of 403" not in e] == []


def test_an_import_over_a_league_changed_elsewhere_shows_the_latest(page):
    use(sleeper_routes())
    page.goto("/team/")
    page.fill("#team-name-input", "Mine")
    expect(page.locator("#save-status")).to_have_text("Saved.")
    page.fill("#import-league", SLEEPER_ID)
    page.click("#import-find")
    expect(page.locator("#import-team option")).to_have_count(4)
    # Another device saves the league meanwhile.
    page.evaluate("""async () => {
        const key = localStorage.getItem('fcc.profile.v1');
        const {leagues} = await (await fetch('/leagues', {headers: {'X-Profile-Key': key}})).json();
        await fetch('/leagues/' + leagues[0].id, {method: 'PUT',
            headers: {'X-Profile-Key': key, 'Content-Type': 'application/json'},
            body: JSON.stringify({name: 'Elsewhere', roster: ['k1']})});
    }""")
    page.click("#import-run")
    expect(page.locator("#import-status")).to_contain_text("changed in another tab or on another device")
    expect(page.locator("#team-name-input")).to_have_value("Elsewhere")
    page.click("#import-run")  # the version is current now
    expect(page.locator("#import-status")).to_contain_text("Imported Touchdown Town")


def test_editing_waits_for_an_import_and_a_double_click_reads_once(page):
    sleeper, _ = use(sleeper_routes())
    page.goto("/team/")
    page.fill("#team-name-input", "Mine")
    expect(page.locator("#save-status")).to_have_text("Saved.")
    page.fill("#import-league", SLEEPER_ID)
    page.dblclick("#import-find")
    expect(page.locator("#import-team option")).to_have_count(4)
    assert sum(1 for url, _, _ in sleeper.calls if url.endswith(f"/league/{SLEEPER_ID}")) == 1

    # Hold the import at the server, and check the roster can't be edited meanwhile.
    held = []
    page.route("**/import", lambda route: held.append(route))
    page.click("#import-run")
    wait = 0
    while not held and wait < 100:
        page.wait_for_timeout(50)
        wait += 1
    expect(page.locator("#team-name-input")).to_be_disabled()
    expect(page.locator("#team-search")).to_be_disabled()
    expect(page.locator("#import-find")).to_be_disabled()
    held[0].continue_()
    expect(page.locator("#import-status")).to_contain_text("Imported Touchdown Town")
    expect(page.locator("#team-name-input")).to_be_enabled()


def test_a_private_league_on_sync_switches_the_form_to_espn(page):
    _, espn = use(espn={"/leagues/777": fixture("espn_league.json")})
    page.goto("/team/")
    page.select_option("#import-provider", "espn")
    page.fill("#import-league", "777")
    page.click("#import-find")
    page.click("#import-run")
    expect(page.locator("#import-sync")).to_be_focused()
    espn.routes["/leagues/777"] = status_error(403)
    page.select_option("#import-provider", "sleeper")
    page.click("#import-sync")
    expect(page.locator("#import-status")).to_contain_text("ESPN says this league is private")
    expect(page.locator("#import-provider")).to_have_value("espn")
    expect(page.locator("#import-s2")).to_be_focused()
