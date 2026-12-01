import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


@pytest.fixture
def sw_page(browser, base_url):
    """A page whose context allows service workers (the shared fixture blocks them)."""
    context = browser.new_context(base_url=base_url, viewport={"width": 390, "height": 800})
    context.route(lambda url: not url.startswith(base_url), lambda route: route.fulfill(status=204, body=""))
    page = context.new_page()
    yield page
    context.close()


def test_manifest_is_installable(page):
    manifest = json.loads(page.request.get("/manifest.webmanifest").text())
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
    sizes = {icon["sizes"] for icon in manifest["icons"] if icon["type"] == "image/png"}
    assert {"192x192", "512x512"} <= sizes
    for icon in manifest["icons"]:
        assert page.request.get(icon["src"]).ok, icon["src"]
    page.goto("/")
    expect(page.locator('link[rel="manifest"]')).to_have_attribute("href", "/manifest.webmanifest")


def test_saved_pages_and_data_work_offline(sw_page):
    page = sw_page
    page.goto("/tiers/?pos=RB&h=ros")
    expect(page.locator(".tier-player").first).to_be_visible()
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()  # now controlled by the worker, which saves the page and its data
    expect(page.locator(".tier-player").first).to_be_visible()
    assert page.evaluate("!!navigator.serviceWorker.controller")

    page.context.set_offline(True)
    page.reload()
    expect(page.locator(".tier-player").first).to_be_visible()
    expect(page.locator(".offline-banner")).to_contain_text("You're offline")

    page.goto("/never-visited/")
    expect(page.locator("h1")).to_have_text("You're offline")

    page.context.set_offline(False)
    page.goto("/tiers/?pos=RB&h=ros")
    expect(page.locator(".tier-player").first).to_be_visible()
    expect(page.locator(".offline-banner")).to_have_count(0)


def test_profile_data_is_never_saved(sw_page):
    page = sw_page
    page.goto("/team/")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    page.evaluate("fetch('/leagues', {headers: {'X-Profile-Key': LeagueStore.profileKey()}})")
    page.wait_for_timeout(300)
    saved = page.evaluate("caches.open('fcc-v3').then(c => c.keys()).then(ks => ks.map(r => new URL(r.url).pathname))")
    assert not [path for path in saved if path.startswith(("/leagues", "/flags/", "/flags?"))] and "/flags" not in saved


def test_a_server_error_falls_back_to_the_saved_copy(sw_page):
    page = sw_page
    page.goto("/tiers/?pos=RB&h=ros")
    expect(page.locator(".tier-player").first).to_be_visible()
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    expect(page.locator(".tier-player").first).to_be_visible()
    page.context.route("**/tiers?*", lambda route: route.fulfill(status=503, body="down"))
    page.reload()
    expect(page.locator(".tier-player").first).to_be_visible()
    expect(page.locator(".offline-banner")).to_contain_text("Couldn't reach the server")
    # Once the server answers again, the banner goes.
    page.context.unroute("**/tiers?*")
    page.evaluate("fetch('/tiers?position=WR&horizon=ros&teams=12')")
    expect(page.locator(".offline-banner")).to_be_hidden()


def test_pages_are_saved_once_per_path(sw_page):
    page = sw_page
    page.goto("/tiers/?pos=RB&h=ros")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    for pos in ("RB", "WR", "TE"):
        page.goto(f"/tiers/?pos={pos}&h=ros")
        expect(page.locator(".tier-player").first).to_be_visible()
    saved = page.evaluate("caches.open('fcc-v3').then(c => c.keys()).then(ks => ks.map(r => new URL(r.url)))"
                          ".then(us => us.filter(u => u.pathname === '/tiers/').map(u => u.search))")
    assert saved == [""]
