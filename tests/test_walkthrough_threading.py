"""Manual-check walkthrough: requester replies from the mailbox Inbox to an agent reply ->
the email joins the same incident's journal, only the new text is translated DE->EN,
no new incident is created.

    python -m pytest -m walkthrough tests/test_walkthrough_threading.py   # -> tests/screenshots/t*.png
"""
from pathlib import Path

import pytest

from .conftest import DE_LAPTOP_REPLY

pytestmark = [pytest.mark.walkthrough, pytest.mark.ui]
SHOTS = Path(__file__).parent / "screenshots"


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def test_walkthrough_threading(stack, console):
    from playwright.sync_api import sync_playwright
    # German incident + an agent reply (Flow C) to the requester
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": DE_LAPTOP_REPLY, "target_lang": "de"}).json()
    initial = next(j for j in console.ticket(rid)["journal"] if j["kind"] == "email")
    dr = console.get(f"/api/email/draft/incident/{rid}", params={"mode": "reply", "journal": initial["rec_id"]}).json()
    console.post(f"/api/email/send/incident/{rid}", json={
        "to": dr["to"], "subject": dr["subject"], "body": DE_LAPTOP_REPLY, "translate": True,
        "translated_text": pv["translated_text"], "machine_text": pv["translated_text"], "target_lang": "de",
        "source_lang": "en", "engine": pv["engine"], "reply_to_journal": initial["rec_id"]})
    count0 = len(console.get("/api/ui/tickets/incident").json())
    hans = console.samples()["samples"][0]["from"]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, base_url=stack["mi"])
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        # Requester mailbox: Inbox -> the agent's German reply -> Reply (quoted history + In-Reply-To)
        page.goto("/ui/mailbox.html")
        page.wait_for_selector("#from option", state="attached")
        page.select_option("#from", hans)
        page.click("#fInbox")
        page.wait_for_selector(".in-item")
        page.wait_for_timeout(800)
        shot(page, "t1_mailbox_inbox_agent_reply")
        page.click("#replyBtn")
        page.wait_for_timeout(500)
        shot(page, "t2_mailbox_reply_with_quoted_history")
        page.click("#send")
        page.wait_for_selector(".outcome")
        page.wait_for_function("[...document.querySelectorAll('#steps li')].some(l => l.innerText.includes('Status=done'))")
        page.wait_for_timeout(1500)
        shot(page, "t3_listener_log_threading_decision", full=True)

        # Console: same incident, journal +1, translated DE->EN (new text only), no new incident
        page.goto(f"/#/incident/{rid}")
        page.evaluate("""async () => { const m = await (await fetch('/api/ui/meta')).json();
            const u = m.users.find(x => x.name === 'Service Desk');
            await fetch('/api/ui/session', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify({rec_id: u.rec_id})}); }""")
        page.reload()
        page.wait_for_selector(".jcard .j-chip")
        page.locator(".jcard").first.scroll_into_view_if_needed()
        page.wait_for_timeout(1000)
        shot(page, f"t4_incident_{num}_journal_reply_translated", full=True)
        page.locator(".jcard").first.locator("[data-v=orig]").click()
        page.wait_for_timeout(1200)
        page.locator(".jcard").first.scroll_into_view_if_needed()
        shot(page, "t5_reply_show_original_full_raw_body")
        page.goto("/#/incidents")
        page.wait_for_selector("#rows tr.clickable")
        page.wait_for_timeout(1200)
        assert len(console.get("/api/ui/tickets/incident").json()) == count0
        shot(page, "t6_incident_list_no_new_incident")
        browser.close()
