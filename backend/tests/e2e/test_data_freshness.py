"""The Data list under every page's title, and the Injury report's collection times."""

import json

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_injury_reports
from app.main import app
from app.models.injuries import InjuryEntry
from app.services.injury_report import InjuryReports

pytestmark = pytest.mark.e2e


def fake_meta(page, stale_injuries=False, synced=True, stale_sync=False, **data):
    meta = {"source": "synced" if synced else "sample", "players": 30, "outlooks": 0, "weeks": [1, 18],
            "current_week": 11, "matchups": True, "stale": stale_sync}
    if synced:
        meta.update(season=2026, scoring="ppr", synced_at="2026-11-20T12:00:00Z", synced_week=11)
    meta["data"] = {
        "datasets": [{"dataset": "injuries", "label": "Injury report", "collected_at": "2026-11-20T09:00:00Z"},
                     {"dataset": "snap_counts", "label": "Snap counts", "collected_at": "2026-11-19T09:00:00Z"}],
        "weather_at": "2026-11-20T06:00:00Z",
        "injury_report": {"collected_at": "2026-11-20T09:00:00Z", "latest_week": 11,
                          "teams": {"BUF": 10, "DET": 11, "KC": 11, "NYJ": 10, "SF": 10},
                          "behind": ["BUF", "NYJ"], "stale": stale_injuries},  # SF is on bye
        **data,
    }
    page.route("**/meta", lambda route: route.fulfill(status=200, content_type="application/json",
                                                      body=json.dumps(meta)))


@pytest.mark.parametrize("path", ["/finder/", "/tiers/", "/start-sit/", "/injuries/"])
def test_every_page_lists_its_data_sources(page, path):
    fake_meta(page)
    page.goto(path)
    sources = page.locator(".masthead-title .data-sources")
    expect(sources.locator("summary")).to_have_text("Data")
    expect(sources.locator("li")).to_have_count(4)
    sources.locator("summary").click()
    items = sources.locator("li")
    expect(items.nth(0)).to_contain_text("Projections and players: synced")
    expect(items.nth(1)).to_contain_text("Injury report: collected")
    expect(items.nth(1)).to_contain_text("through week 11")
    expect(items.nth(2)).to_contain_text("Weather forecasts: made")
    expect(items.nth(3)).to_contain_text("Snap counts: collected")
    assert not page.problems.errors


def test_a_stale_injury_report_is_called_out(page):
    fake_meta(page, stale_injuries=True)
    page.goto("/finder/")
    sources = page.locator(".data-sources")
    expect(sources.locator("summary")).to_have_text("Data (some out of date)")
    sources.locator("summary").click()
    expect(sources.locator("li.is-stale")).to_contain_text("more than 2 days ago")


def test_sample_data_has_no_data_list(page):
    fake_meta(page, synced=False)
    page.goto("/finder/")
    expect(page.locator(".masthead-title .data-notice")).to_have_text("Showing sample players, not real projections.")
    expect(page.locator(".data-sources")).to_have_count(0)


@pytest.fixture
def report():
    app.dependency_overrides[get_injury_reports] = lambda: InjuryReports(
        season=2026, weeks={11: [InjuryEntry(player_id="9221", status="Out", injury="Ankle", new=True)]}, synced=[])


def test_injury_page_says_when_reports_were_collected_and_who_is_behind(page, report):
    fake_meta(page)
    page.goto("/injuries/")
    freshness = page.locator("#injury-freshness")
    expect(freshness).to_contain_text("Reports collected")
    expect(freshness).to_contain_text("BUF, NYJ haven't filed a week 11 report yet.")
    expect(freshness).not_to_have_class("data-status is-error")


def test_injury_page_warns_when_the_report_is_stale(page, report):
    fake_meta(page, stale_injuries=True)
    page.goto("/injuries/")
    freshness = page.locator("#injury-freshness")
    expect(freshness).to_contain_text("hasn't been collected in more than 2 days")
    expect(freshness).to_have_class("data-status is-error")


def test_nothing_breaks_without_collected_data(page):
    page.goto("/injuries/")  # the real /meta: sample data, no collected database
    expect(page.locator("#injury-status")).to_contain_text("synced injury statuses")
    expect(page.locator("#injury-freshness")).to_have_text("")
    expect(page.locator(".data-sources")).to_have_count(0)
    assert not page.problems.errors


def test_stale_projections_say_so_in_words(page):
    fake_meta(page, stale_sync=True)
    page.goto("/finder/")
    page.locator(".data-sources summary").click()
    expect(page.locator(".data-sources li").first).to_contain_text("(week 11, may be out of date)")


def test_format_when(page):
    page.goto("/finder/")
    when = page.evaluate("""() => {
        const now = new Date(2026, 10, 20, 15, 0);  // Fri Nov 20, 3 pm, local time
        const f = (d) => window.PlayerUI.formatWhen(d && d.toISOString(), now);
        return {
            today: f(new Date(2026, 10, 20, 9, 5)),
            yesterday: f(new Date(2026, 10, 19, 21, 0)),
            week: f(new Date(2026, 10, 16, 8, 0)),
            old: f(new Date(2026, 10, 2, 8, 0)),
            future: f(new Date(2026, 10, 25, 8, 0)),
            bad: window.PlayerUI.formatWhen("not a time", now),
            none: window.PlayerUI.formatWhen(null, now),
        };
    }""")
    assert when["today"].startswith("today ") and when["yesterday"].startswith("yesterday ")
    assert when["week"].startswith("Mon ")
    assert "Nov" in when["old"] and "Nov" in when["future"]  # a date, not a weekday that looks like this week
    assert when["bad"] == "" and when["none"] == ""
