import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_injury_reports
from app.main import app
from app.models.injuries import InjuryEntry
from app.services.injury_report import InjuryReports
from tests.e2e.conftest import XSS_NAME

pytestmark = pytest.mark.e2e

REPORTS = InjuryReports(
    season=2026,
    weeks={
        9: [InjuryEntry(player_id="9221", status="Questionable", practice="Limited in practice", injury="Ankle",
                        new=True)],
        10: [
            InjuryEntry(player_id="9221", status="Out", practice="Did not practice", injury="Ankle",
                        last_week="Questionable"),
            InjuryEntry(player_id="666", status="Doubtful", injury="Hamstring", new=True),
        ],
    },
    synced=[InjuryEntry(player_id="500", status="Injured reserve", source="status")],
)


@pytest.fixture(autouse=True)
def fake_reports():
    app.dependency_overrides[get_injury_reports] = lambda: REPORTS
    yield


def names(page, section):
    return page.locator(f"#{section}-list .injury-item .ss-chip-name").all_inner_texts()


def test_new_injuries_come_first_and_filters_narrow_them(page):
    page.goto("/injuries/")
    expect(page.locator("#injury-status")).to_contain_text("Week 10 injury report")
    expect(page.locator("#new-list .injury-item")).to_have_count(1)
    assert names(page, "new") == [XSS_NAME]  # inserted as text, never as markup
    assert names(page, "still") == ["Down Espn", "Jahmyr Gibbs"]  # IR before Out
    expect(page.locator("#still-list .injury-badge").first).to_have_text("IR (Injured reserve)")
    expect(page.locator("#still-list")).to_contain_text("Last report: Questionable")

    page.click('#injury-pos button[data-pos="RB"]')
    assert names(page, "still") == ["Jahmyr Gibbs"]
    expect(page.locator("#new-list")).to_contain_text("No players (RB) are new to the report")
    assert "pos=RB" in page.url

    page.select_option("#injury-week", "9")
    expect(page.locator("#injury-status")).to_contain_text("Week 9 injury report")
    assert names(page, "new") == ["Jahmyr Gibbs"]
    assert "week=9" in page.url
    assert not page.evaluate("window.__pwned")
    assert not page.problems.errors


def test_lineup_and_flagged_need_setting_up_first(page):
    page.goto("/injuries/?show=lineup")
    expect(page.locator("#new-list")).to_contain_text("Add your roster on My team")
    page.click('#injury-show button[data-show="flagged"]')
    expect(page.locator("#new-list")).to_contain_text("You haven't flagged anyone yet")

    page.click('#injury-show button[data-show="all"]')
    page.locator('#still-list .injury-item[data-player="9221"] .flag-toggle').click()
    page.click('#injury-show button[data-show="flagged"]')
    assert names(page, "still") == ["Jahmyr Gibbs"]
    assert not page.problems.errors


def test_a_failed_week_keeps_the_controls_on_the_report_shown(page):
    page.goto("/injuries/")
    expect(page.locator("#injury-status")).to_contain_text("Week 10")
    page.route("**/injuries?week=9", lambda route: route.abort())
    page.select_option("#injury-week", "9")
    expect(page.locator("#new-list")).to_contain_text("Try again")
    expect(page.locator("#injury-week")).to_have_value("10")
    assert "week=" not in page.url
