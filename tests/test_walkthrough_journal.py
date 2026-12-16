"""Screenshot walkthrough: journal record view, emails in the Translate dialog, detect once.

    python -m pytest -m walkthrough tests/test_walkthrough_journal.py   # -> tests/screenshots/j*.png
"""
from pathlib import Path

import pytest

pytestmark = [pytest.mark.walkthrough, pytest.mark.ui]
SHOTS = Path(__file__).parent / "screenshots"


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def test_walkthrough_journal(stack, console):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, base_url=stack["mi"])
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        # 1. Requester mailbox: FR follow-up on #10002 -> listener log with one link and one detect
        page.goto("/ui/mailbox.html")
        page.wait_for_selector(".sample")
        page.locator(".sample", has_text="Follow-up on Incident #10002").click()
        page.click("#send")
        page.wait_for_selector(".outcome")
        page.wait_for_function("[...document.querySelectorAll('#steps li')].some(l => l.innerText.includes('Status=done'))")
        page.wait_for_timeout(2000)
        shot(page, "j1_mailbox_followup_one_link_one_detect", full=True)

        # 2. Incident 10002 Activity History: the globe icon and its tooltip
        rid = next(r["rec_id"] for r in console.get("/api/ui/tickets/incident").json() if r["number"] == 10002)
        page.goto(f"/#/incident/{rid}")
        page.evaluate("""async () => { const m = await (await fetch('/api/ui/meta')).json();
            const u = m.users.find(x => x.name === 'Service Desk');
            await fetch('/api/ui/session', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify({rec_id: u.rec_id})}); }""")
        page.reload()
        icon = page.locator(".jcard.email [data-jopen]").first
        icon.wait_for()
        icon.scroll_into_view_if_needed()
        icon.hover()
        # headless browsers do not paint native tooltips: draw the title text next to the icon for the screenshot
        page.evaluate("""() => { const a = document.querySelector('.jcard.email [data-jopen]'); const r = a.getBoundingClientRect();
            const t = document.createElement('div'); t.id = 'shotTip'; t.textContent = a.title;
            t.style.cssText = `position:fixed;left:${r.left - 40}px;top:${r.bottom + 6}px;background:#ffffe1;border:1px solid #767676;`
              + `padding:2px 6px;font:12px Segoe UI;z-index:999;box-shadow:1px 1px 3px rgba(0,0,0,.3)`;
            document.body.appendChild(t); }""")
        journal_before = page.locator(".jcard").count()
        shot(page, "j2_activity_history_globe_tooltip")

        # 3. the opened Journal.Email record view with its toolbar
        page.evaluate("document.getElementById('shotTip') && document.getElementById('shotTip').remove()")
        icon.click()
        page.wait_for_selector("#jrTranslate")
        page.wait_for_timeout(800)
        shot(page, "j3_email_record_view", full=True)

        # 4. translate that email to DE from the record view
        page.click("#jrTranslate")
        page.wait_for_selector("#tdGo")
        page.select_option("#tdLang", "de")
        shot(page, "j4a_translate_dialog_from_record")
        page.click("#tdGo")
        page.wait_for_selector(".modal", state="detached")
        page.wait_for_selector(".tr-card")
        page.wait_for_timeout(1000)
        shot(page, "j4b_email_record_translated_de", full=True)
        page.click("text=Back to Incident")
        page.wait_for_selector(".jcard")
        page.wait_for_timeout(1500)
        assert page.locator(".jcard").count() == journal_before
        shot(page, "j4c_incident_unchanged_after_email_translation", full=True)

        # 5. incident Translate dialog: Emails (N) collapsed and unticked by default
        page.evaluate("window.scrollTo(0,0); document.getElementById('view').scrollTop = 0")
        page.click("#qaTranslate")
        page.wait_for_selector("#tdEmails", state="attached")
        shot(page, "j5a_dialog_emails_collapsed_unticked")
        page.click("#tdEmails summary")
        page.wait_for_timeout(400)
        shot(page, "j5b_dialog_emails_expanded")
        page.click("#tdCancel")

        # 6. Translation Log for that email
        jid = page.get_attribute(".jcard.email [data-jopen]", "data-jopen")
        page.goto("/#/admin/log")
        page.wait_for_selector("#lf [data-f=rec]")
        page.fill("#lf [data-f=rec]", jid[:8])
        page.dispatch_event("#lf [data-f=rec]", "change")
        page.wait_for_timeout(2500)
        shot(page, "j6_translation_log_for_email")
        browser.close()
