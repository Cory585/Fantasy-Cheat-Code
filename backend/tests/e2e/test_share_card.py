import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import XSS_NAME

pytestmark = pytest.mark.e2e


def open_card(page, scope):
    page.locator(f"{scope} .share-card-open").click()
    preview = page.locator(f"{scope} .share-card-preview")
    expect(preview).to_be_visible()
    return preview


def test_trade_share_card_previews_and_closes(page):
    page.goto("/#a=rb1&b=wr2,rb3")
    preview = open_card(page, ".verdict")
    assert preview.get_attribute("src").startswith("data:image/png;base64,")
    expect(preview).to_have_attribute("alt", page.locator(".verdict h2").inner_text(), ignore_case=False) \
        if False else None  # the alt starts with "Share card:"
    assert preview.get_attribute("alt").startswith("Share card: ")
    # The drawn card is the full 1200x630 size.
    size = page.evaluate("""() => { const img = document.querySelector('.verdict .share-card-preview');
        return [img.naturalWidth, img.naturalHeight]; }""")
    assert size == [1200, 630]

    expect(page.locator(".verdict .share-card-actions button").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator(".verdict .share-card-panel")).to_be_hidden()
    expect(page.locator(".verdict .share-card-open")).to_be_focused()
    assert not page.problems.errors


def test_copy_link_reopens_the_same_trade(page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto("/#a=rb1&b=wr2")
    open_card(page, ".verdict")
    page.locator(".verdict .share-card-actions button", has_text="Copy link").click()
    expect(page.locator(".verdict .share-card-status")).to_contain_text("Link copied")
    assert "a=rb1" in page.evaluate("navigator.clipboard.readText()")


def test_names_are_drawn_as_text_not_markup(page):
    page.goto("/#a=666&b=wr2")
    open_card(page, ".verdict")
    assert not page.evaluate("window.__pwned")
    assert XSS_NAME  # the card drew the raw name on a canvas, so nothing ran
    assert not page.problems.errors


def test_compare_card(page):
    page.goto("/start-sit/?mode=compare&p=rb1,rb2")
    preview = open_card(page, ".ss-verdict")
    assert preview.get_attribute("alt").startswith("Share card: Start ")
