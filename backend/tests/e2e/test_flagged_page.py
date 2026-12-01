"""The Flagged page: flagging from its search, private notes, and the name/note filter."""

import pytest
from playwright.sync_api import expect

from app.api.dependencies import get_injury_reports
from app.main import app
from app.models.injuries import InjuryEntry
from app.services.injury_report import InjuryReports

pytestmark = pytest.mark.e2e


def flag_from_search(page, query, name):
    page.fill("#flag-search", query)
    page.locator("#flag-results [role=option]", has_text=name).first.click()
    expect(page.locator(f'#flagged-list .ss-chip-name:text-is("{name}")')).to_have_count(1)


def write_note(page, player_id, text):
    row = page.locator(f'#flagged-list [data-player="{player_id}"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill(text)
    row.locator(".flag-note-form button[type=submit]").click()
    expect(row.locator(".flag-note-form")).to_be_hidden()
    return row


def test_notes_save_edit_filter_and_clear(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    flag_from_search(page, "Falcone", "Joe Falcone")

    row = page.locator('#flagged-list [data-player="9221"]')
    expect(row.locator(".flag-note-edit")).to_have_text("Add note")
    row = write_note(page, "9221", "monitor after bye")
    expect(row.locator(".flag-note-text")).to_have_text("monitor after bye")
    expect(row.locator(".flag-note-edit")).to_have_text("Edit note")
    expect(row.locator(".flag-note-edit")).to_be_focused()

    # The filter matches notes as well as names, and lives in the URL.
    page.fill("#flagged-filter", "bye")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)
    expect(page.locator("#results-note")).to_contain_text("matching “bye”")
    assert "q=bye" in page.url
    page.reload()
    expect(page.locator("#flagged-filter")).to_have_value("bye")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)
    expect(page.locator('#flagged-list [data-player="9221"] .flag-note-text')).to_have_text("monitor after bye")
    page.fill("#flagged-filter", "")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(2)

    # Escape closes the form without saving; an empty note clears it.
    row = page.locator('#flagged-list [data-player="9221"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill("not saved")
    row.locator(".flag-note-input").press("Escape")
    expect(row.locator(".flag-note-text")).to_have_text("monitor after bye")
    write_note(page, "9221", "")
    expect(row.locator(".flag-note-text")).to_have_text("")
    expect(row.locator(".flag-note-edit")).to_have_text("Add note")
    assert not page.problems.errors


def test_unflagging_drops_the_note(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    write_note(page, "9221", "handcuff")
    page.locator('#flagged-list [data-player="9221"] .flag-toggle').click()
    expect(page.locator("#flagged-list .finder-item")).to_have_count(0)

    page.goto("/player/?id=9221")
    flag = page.locator(".profile-flag")
    flag.locator(".flag-toggle").click()
    expect(flag.locator(".flag-note-edit")).to_have_text("Add note")  # the old note didn't come back
    expect(flag.locator(".flag-note-text")).to_have_text("")


def test_a_note_is_text_not_markup(page):
    script = '<img src=x onerror="window.__pwned=1">'
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    row = write_note(page, "9221", script)
    expect(row.locator(".flag-note-text")).to_have_text(script)
    expect(row.locator(".flag-note-text img")).to_have_count(0)
    assert not page.evaluate("window.__pwned")


def test_a_long_note_is_cut_at_the_limit(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    row = write_note(page, "9221", "x" * 250)
    expect(row.locator(".flag-note-text")).to_have_text("x" * 200)  # the input stops at 200


def test_a_failed_note_says_why_and_keeps_the_form(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    page.route("**/flags/9221", lambda route: route.fulfill(
        status=503, json={"detail": "Leagues can't be saved right now.", "code": "leagues_unavailable"})
        if route.request.method == "PUT" else route.continue_())
    row = page.locator('#flagged-list [data-player="9221"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill("try later")
    row.locator(".flag-note-form button[type=submit]").click()
    expect(row.locator(".flag-note-error")).to_have_text("Leagues can't be saved right now.")
    expect(row.locator(".flag-note-input")).to_have_value("try later")


def test_the_note_follows_the_player_to_their_profile_and_the_injury_report(page):
    app.dependency_overrides[get_injury_reports] = lambda: InjuryReports(
        season=2026, weeks={10: [InjuryEntry(player_id="9221", status="Out", injury="Ankle", new=True)]}, synced=[])
    page.goto("/player/?id=9221")
    flag = page.locator(".profile-flag")
    expect(flag.locator(".flag-note")).to_be_hidden()  # nothing to note on until flagged
    flag.locator(".flag-toggle").click()
    flag.locator(".flag-note-edit").click()
    flag.locator(".flag-note-input").fill("starter's contract ends next year")
    flag.locator(".flag-note-form button[type=submit]").click()
    expect(flag.locator(".flag-note-text")).to_have_text("starter's contract ends next year")

    page.goto("/injuries/?show=flagged")
    line = page.locator('#new-list [data-player="9221"] .flag-note.is-line')
    expect(line).to_be_visible()
    expect(line).to_contain_text("starter's contract ends next year")
    # Players without a note show no empty note line.
    page.goto("/injuries/")
    expect(page.locator(".flag-note.is-line:visible")).to_have_count(1)


def test_unflagging_with_the_note_form_open_closes_it_and_the_list_keeps_updating(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    row = page.locator('#flagged-list [data-player="9221"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill("half typed")
    row.locator(".flag-toggle").click()
    expect(page.locator("#flagged-list .finder-item")).to_have_count(0)  # redrawn, not held back
    flag_from_search(page, "Falcone", "Joe Falcone")  # later changes still show
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)


def test_focus_goes_to_the_heading_when_a_note_filter_drops_the_row(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    write_note(page, "9221", "monitor after bye")
    page.fill("#flagged-filter", "bye")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)
    row = page.locator('#flagged-list [data-player="9221"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill("starter now")
    row.locator(".flag-note-form button[type=submit]").click()
    expect(page.locator("#flagged-list .finder-item")).to_have_count(0)
    expect(page.locator("#results-heading")).to_be_focused()


def test_a_change_from_another_tab_waits_for_an_open_note_form(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    row = page.locator('#flagged-list [data-player="9221"]')
    row.locator(".flag-note-edit").click()
    row.locator(".flag-note-input").fill("still typing")

    other = page.context.new_page()  # same profile (shared localStorage)
    other.goto("/flagged/")
    expect(other.locator("#flag-search")).to_be_enabled()
    flag_from_search(other, "Falcone", "Joe Falcone")
    other.close()

    page.wait_for_timeout(500)
    expect(row.locator(".flag-note-input")).to_have_value("still typing")  # not thrown away
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)
    row.locator(".flag-note-input").press("Escape")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(2)  # caught up once closed


def test_the_filter_ignores_accents(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    write_note(page, "9221", "Núñez is the handcuff")
    page.fill("#flagged-filter", "nunez")
    expect(page.locator("#flagged-list .finder-item")).to_have_count(1)


def test_the_note_is_labelled_for_screen_readers(page):
    page.goto("/flagged/")
    expect(page.locator("#flag-search")).to_be_enabled()
    flag_from_search(page, "Gibbs", "Jahmyr Gibbs")
    row = write_note(page, "9221", "handcuff")
    expect(row.locator(".flag-note-shown")).to_have_text("Your note: handcuff")
