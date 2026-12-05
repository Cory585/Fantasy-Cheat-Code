import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_defense_breakdowns
from app.main import app
from app.services.defense_breakdown import DefenseBreakdowns
from app.services.special_teams import ModelEstimate, TeamModels
from tests.test_defense_breakdown import league_db  # noqa: F401 - pytest fixture

pytestmark = pytest.mark.e2e


@pytest.fixture
def defenses(league_db):  # noqa: F811
    app.dependency_overrides[get_defense_breakdowns] = lambda: DefenseBreakdowns(league_db)


def test_team_breakdown_and_league_table(page, defenses):
    page.goto("/defense/?team=BUF")
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    expect(page.locator("#data-status")).to_have_text("2025 season through week 6.")
    cards = page.locator("#df-groups .df-card")
    expect(cards).to_have_count(4)
    expect(cards.first.locator(".df-card-rank-num")).to_have_text("1st")  # most sacks and pressure
    expect(page.locator("#df-units .df-card")).to_have_count(4)
    expect(page.locator("#df-allowed .df-allowed-tile")).to_have_count(4)
    expect(page.locator("#df-table-body tr")).to_have_count(4)

    # Sort the table by corners, then pick a team from it.
    page.click("button[data-key='CB']")
    expect(page.locator("#df-table-body tr").first.locator("th")).to_have_text("NYJ")
    page.click("#df-table-body button[data-team='NYJ']")
    expect(page.locator("#df-team-name")).to_have_text("NYJ")
    assert page.url.endswith("/defense/?team=NYJ")

    # The choice is remembered for the next visit.
    page.goto("/defense/")
    expect(page.locator("#team-select")).to_have_value("NYJ")
    assert not page.problems.errors


def test_picking_a_team_from_the_table_moves_focus_to_its_heading(page, defenses):
    page.goto("/defense/?team=BUF")
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    page.focus("#df-table-body button[data-team='NYJ']")
    page.keyboard.press("Enter")
    heading = page.locator("#df-team-name")
    expect(heading).to_have_text("NYJ")
    expect(heading).to_be_focused()


def test_switching_teams_dims_the_old_one_while_loading(page, defenses):
    page.goto("/defense/?team=BUF")
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    held = []
    page.route("**/defenses/NYJ?*", lambda route: held.append(route))
    page.select_option("#team-select", "NYJ")
    team = page.locator("#df-team")
    expect(team).to_have_attribute("aria-busy", "true")
    expect(team).to_have_class("is-stale")
    for _ in range(100):  # up to 5 seconds, so a request that never comes fails instead of hanging
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the NYJ request never went out"
    held[0].continue_()
    expect(page.locator("#df-team-name")).to_have_text("NYJ")
    expect(team).to_have_attribute("aria-busy", "false")
    expect(team).not_to_have_class("is-stale")


def test_failed_switch_puts_the_select_back(page, defenses):
    page.goto("/defense/?team=BUF")
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    page.route("**/defenses/NYJ?*", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body='{"detail": "Something went wrong on the server. Try again in a moment.", "code": "internal_error"}'))
    page.select_option("#team-select", "NYJ")
    error = page.locator("#df-error")
    expect(error).to_contain_text("Something went wrong on the server")
    # Buffalo is still on screen, so the select says Buffalo, not the team that failed.
    expect(page.locator("#team-select")).to_have_value("BUF")
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    page.unroute("**/defenses/NYJ?*")
    error.get_by_role("button", name="Try again").click()
    expect(page.locator("#df-team-name")).to_have_text("NYJ")
    expect(page.locator("#team-select")).to_have_value("NYJ")


def test_without_data_says_stats_are_not_available_yet(page):
    page.goto("/defense/")
    expect(page.locator("#df-error")).to_contain_text("Defense stats aren't available yet")
    expect(page.locator("#df-error")).not_to_contain_text("python -m")
    expect(page.locator("#df-team")).to_be_hidden()


@pytest.fixture
def week_defenses(defenses):
    from tests.test_best_defenses import use
    use(TeamModels(dst={"BUF": {7: ModelEstimate(12.0, (("opponent's Vegas total", 3.0),))},
                        "MIA": {7: ModelEstimate(6.0)}}))


def test_best_defenses_this_week(page, week_defenses):
    page.goto("/defense/")
    rows = page.locator("#df-week-list .df-week-row")
    expect(rows).to_have_count(2)
    # The matchup model lifts Buffalo over Miami's higher provider projection.
    expect(rows.first.locator(".df-week-team")).to_have_text("BUF D/ST")
    expect(rows.first.locator(".df-week-opp")).to_have_text("vs MIA")
    expect(rows.first.locator(".df-game-factors")).to_contain_text("Vegas")
    expect(page.locator("#df-week-extra")).to_contain_text("On bye: KC.")
    expect(page.locator("#df-week-extra")).to_contain_text("Already final:")
    expect(page.locator("#df-week-more")).to_be_hidden()

    # A team's name opens its breakdown below.
    rows.first.locator(".df-week-team").click()
    expect(page.locator("#df-team-name")).to_have_text("Buffalo Bills")
    expect(page.locator("#df-team-name")).to_be_focused()
    assert not page.problems.errors


def test_best_defenses_marks_your_team(page, week_defenses):
    page.goto("/team/")
    page.evaluate("""async () => {
      await window.LeagueStore.create({name: "Home", roster: ["MIA"]});
    }""")
    page.goto("/defense/")
    mia = page.locator("#df-week-list .df-week-row", has_text="MIA D/ST")
    expect(mia.locator(".chip")).to_be_visible()
    expect(mia.locator(".chip")).to_have_text("On your team")
    expect(page.locator("#df-week-list .df-week-row", has_text="BUF D/ST").locator(".chip")).to_be_hidden()


def test_week_picker_more_and_retry(page, defenses):
    from app.api.dependencies import get_matchups, get_player_repository
    from app.data.repository import InMemoryPlayerRepository
    from app.models.player import Player, Position
    from app.services.matchups import Game, MatchupData

    teams = [f"T{i:02d}" for i in range(10)]
    players = [Player(id=t, name=f"{t} D/ST", position=Position.DST, team=t, ros_projection=50.0,
                      weekly_projections={w: {"sleeper": 5.0 + i, "espn": 5.0 + i} for w in (7, 8)})
               for i, t in enumerate(teams)]
    schedule = {t: {w: Game(w, teams[(i + 1) % 10], i % 2 == 0, played=False) for w in (7, 8)}
                for i, t in enumerate(teams)}
    data = MatchupData(season=2025, schedule=schedule)
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2025, "weeks": [7, 8]})
    app.dependency_overrides[get_player_repository] = lambda: InMemoryPlayerRepository(players)

    page.goto("/defense/")
    rows = page.locator("#df-week-list .df-week-row")
    expect(rows).to_have_count(8)
    expect(page.locator("#df-week-status")).to_have_text("Week 7: 10 defenses still to play, T09 D/ST ranked first.")
    page.click("#df-week-more")
    expect(rows).to_have_count(10)
    expect(page.locator("#df-week-more")).to_have_text("Show fewer")
    # Teams without defense stats can't open a breakdown, so their names aren't buttons.
    expect(page.locator("#df-week-list button.df-week-team")).to_have_count(0)

    # A failed week puts the picker back on the week shown, and Try again loads it.
    page.route("**/defenses/week?week=8", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body='{"detail": "Something went wrong on the server. Try again in a moment.", "code": "internal_error"}'))
    page.select_option("#df-week-select", "8")
    expect(page.locator("#df-week-error")).to_contain_text("Something went wrong")
    expect(page.locator("#df-week-select")).to_have_value("7")
    page.unroute("**/defenses/week?week=8")
    page.locator("#df-week-error").get_by_role("button", name="Try again").click()
    expect(page.locator("#df-week-select")).to_have_value("8")
    expect(page.locator("#df-week-error")).to_be_hidden()
    expect(page.locator("#df-week-status")).to_contain_text("Week 8:")


def test_fantasy_playoffs_follow_the_leagues_weeks(page, defenses):
    from app.api.dependencies import get_matchups
    from app.services.matchups import Game, MatchupData

    games = {"BUF": {14: Game(14, "MIA", True, False), 16: Game(16, "NYJ", False, False),
                     17: Game(17, "NE", True, False)}}
    models = TeamModels(dst={"BUF": {14: ModelEstimate(9.5)}})
    data = MatchupData(season=2025, schedule=games, team_models=models)
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2025, "weeks": [7, 18]})

    page.goto("/defense/?team=BUF")
    expect(page.locator("#playoffs-heading")).to_have_text("Fantasy playoffs, weeks 15–17")
    expect(page.locator("#df-playoffs .df-game")).to_have_count(3)
    expect(page.locator("#df-playoffs-note")).to_contain_text("On bye in week 15")

    page.evaluate("""async () => {
        await window.LeagueStore.create({name: "Home", roster: [], settings: {playoff_weeks: [14, 16]}});
    }""")
    page.reload()
    expect(page.locator("#playoffs-heading")).to_have_text("Fantasy playoffs, weeks 14–16")
    first = page.locator("#df-playoffs .df-game").first
    expect(first.locator(".df-game-opp")).to_have_text("vs MIA")
    expect(first.locator(".df-game-points")).to_have_text("9.5")
    expect(page.locator("#df-playoffs-note")).to_contain_text("On bye in week 15")
    assert not page.problems.errors
