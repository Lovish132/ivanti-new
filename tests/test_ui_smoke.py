"""Playwright smoke test of the console (drives the installed Microsoft Edge)."""
import pytest

from .conftest import DE_LAPTOP_REPLY

pytestmark = pytest.mark.ui
TIMEOUT = 90_000


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        yield b
        b.close()


@pytest.fixture()
def page(browser, stack):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900}, base_url=stack["mi"])
    pg = ctx.new_page()
    pg.set_default_timeout(TIMEOUT)
    yield pg
    ctx.close()


def login(page, name):
    page.evaluate("""async (n) => { const m = await (await fetch('/api/ui/meta')).json();
        const u = m.users.find(x => x.name.startsWith(n));
        await fetch('/api/ui/session', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify({rec_id: u.rec_id})}); }""", name)


def test_list_record_translate_and_reply(page, console):
    rid = console.new_de_incident()
    page.goto("/#/incidents")
    page.wait_for_selector("#rows tr.clickable")
    # record: inline translation chip
    page.goto(f"/#/incident/{rid}")
    page.wait_for_selector(".tr-chip.done")
    assert "DE→EN" in page.inner_text(".rec-tr")
    # Flow B as Marco
    login(page, "Marco")
    page.goto(f"/#/incident/{rid}")
    page.reload()
    page.click("#qaTranslate")
    page.wait_for_selector("#tdGo")
    assert page.input_value("#tdLang") == "it"
    page.click("#tdGo")
    page.wait_for_selector(".modal", state="detached")
    page.wait_for_function("document.querySelector('.fbox.tr-on') && document.querySelector('.fbox.tr-on').innerText.includes('Il portatile')")
    # Flow C as Service Desk
    login(page, "Service Desk")
    page.reload()
    page.click("[data-mail=reply]")
    page.wait_for_selector("#mBody")
    page.evaluate("t => { const b = document.getElementById('mBody'); b.innerText = t; b.dispatchEvent(new Event('input')); }",
                  DE_LAPTOP_REPLY)
    page.click("#mPrev")
    page.wait_for_selector("#mTrText")
    assert "Vielen Dank" in page.input_value("#mTrText")


def test_integrations_tab_switch_during_load_shows_no_error(page, console):
    """Switching Integrations tabs while the engine page is still loading must not show
    'Could not load this page' (the late engine page used to overwrite the new tab)."""
    page.goto("/#/incidents")
    login(page, "Service Desk")
    page.goto("/#/integrations/engine")
    page.evaluate("location.hash = '#/integrations/wsc'")      # switch before the engine page finished
    page.wait_for_selector("#wSave")
    page.wait_for_timeout(4000)                                  # let the old engine request finish
    assert "Could not load this page" not in page.inner_text("#view")
    assert page.is_visible("#wSave")
    # the engine page itself still loads normally, with the provider label
    page.goto("/#/integrations/engine")
    page.wait_for_selector("#gkTitle", state="attached")
    assert "Could not load this page" not in page.inner_text("#view")
