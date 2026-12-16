"""Screenshot walkthrough of the fixes and the notes feature (Playwright + installed Edge).

    python -m pytest -m walkthrough            # writes tests/screenshots/*.png

Runs on its own fresh test stack, so the first German email becomes Incident 10004.
"""
from pathlib import Path

import pytest

from .conftest import DE_LAPTOP_REPLY, TS_SLOW_URL, TS_URL

pytestmark = [pytest.mark.walkthrough, pytest.mark.ui]
SHOTS = Path(__file__).parent / "screenshots"
T = 90_000


def login(page, name):
    page.evaluate("""async (n) => { const m = await (await fetch('/api/ui/meta')).json();
        const u = m.users.find(x => x.name.startsWith(n));
        await fetch('/api/ui/session', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify({rec_id: u.rec_id})}); }""", name)
    page.reload()


def shot(page, name, full=False):
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def type_body(page, text):
    page.evaluate("t => { const b = document.getElementById('mBody'); b.innerText = t; b.dispatchEvent(new Event('input')); }", text)


def test_walkthrough(stack, console):
    from playwright.sync_api import sync_playwright
    a = console.admin
    # --- data: 10004 (German) with Re-translate + replies EN->DE and EN->PT; plus one English ticket
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "en", "force": True,
                 "fields": [{"obj": "incident", "rec_id": rid, "field": "Subject"}]})
    for lang in ("de", "pt"):
        pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": DE_LAPTOP_REPLY, "target_lang": lang}).json()
        dr = console.get(f"/api/email/draft/incident/{rid}").json()
        console.post(f"/api/email/send/incident/{rid}", json={"to": dr["to"], "subject": dr["subject"], "body": DE_LAPTOP_REPLY,
                     "translate": True, "translated_text": pv["translated_text"], "machine_text": pv["translated_text"],
                     "target_lang": lang, "source_lang": "en", "engine": pv["engine"]})
    emma = next(u for u in console.get("/api/ui/people").json() if u["display_name"] == "Emma Johnson")
    console.wait_listener(console.send_mail(emma["email"], "Keyboard not working",
                                            "Hello, my keyboard is not working since this morning. Please help. Thanks"))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, base_url=stack["mi"])
        page = ctx.new_page()
        page.set_default_timeout(T)
        page.goto("/#/incidents")
        login(page, "Service Desk")

        # 1. list badges
        page.wait_for_selector("#rows tr.clickable")
        page.wait_for_timeout(1500)
        shot(page, "01_list_badges")
        # 2. header badge of 10004
        page.goto(f"/#/incident/{rid}")
        page.wait_for_selector(".rec-tr .lang")
        page.wait_for_timeout(1500)
        shot(page, f"02_header_badge_{num}")

        # 4. double click -> one call (before the timeout test, so the log is easy to read)
        login(page, "Marco")
        page.goto(f"/#/incident/{rid}")
        page.click("#qaTranslate")
        page.select_option("#tdLang", "fr")
        page.dblclick("#tdGo")
        page.wait_for_selector(".modal", state="detached")
        page.wait_for_timeout(1500)
        login(page, "Service Desk")
        page.goto("/#/admin/log")
        page.wait_for_selector("#lf [data-f=flow]")
        page.select_option("#lf [data-f=flow]", "on_demand")
        page.wait_for_timeout(2000)
        shot(page, "04_double_click_one_call_per_field")

        # 3. timeout error (slow service, RequestTimeoutSeconds = 1)
        old = console.put_settings(request_timeout_seconds=1)
        wsc = next(e for e in a.get("/api/admin/wsc").json()["environments"] if e["env"] == "Dev")
        body = {"auth_header": wsc["auth_header"], "timeout_seconds": wsc["timeout_seconds"], "retries": wsc["retries"]}
        a.put("/api/admin/wsc/Dev", json={"base_url": TS_SLOW_URL, **body})
        try:
            login(page, "Marco")
            page.goto(f"/#/incident/{rid}")
            page.click("#qaTranslate")
            page.select_option("#tdLang", "es")
            page.click("#tdGo")
            page.wait_for_selector(".toast.err")
            shot(page, "03_timeout_error")
            login(page, "Service Desk")
            page.goto("/#/admin/log")
            page.wait_for_selector("#lf [data-f=status]")
            page.select_option("#lf [data-f=status]", "failed")
            page.wait_for_timeout(2000)
            shot(page, "03b_timeout_in_log")
        finally:
            a.put("/api/admin/wsc/Dev", json={"base_url": TS_URL, **body})
            console.put_settings(request_timeout_seconds=old["request_timeout_seconds"])

        # 5. Integrations label: Groq base URL + gsk_ key; then an xai- key -> warning
        login(page, "Service Desk")
        try:
            a.put("/api/admin/engine", json={"active": "grok", "grok": {"base_url": "https://api.groq.com/openai/v1",
                  "model": "llama-3.3-70b-versatile", "api_key": "gsk_demo_key_for_label_only"}})
            page.goto("/#/integrations/engine")
            page.wait_for_selector("#gkTitle")
            shot(page, "05_integrations_label_groq", full=True)
            a.put("/api/admin/engine", json={"active": "grok", "grok": {"base_url": "https://api.groq.com/openai/v1",
                  "model": "llama-3.3-70b-versatile", "api_key": "xai-demo_key_for_label_only"}})
            page.reload()
            page.wait_for_selector("#gkWarn")
            shot(page, "05b_integrations_key_mismatch_warning", full=True)
        finally:
            a.post("/api/admin/engine/reset")

        # 6. add a note
        page.goto(f"/#/incident/{rid}")
        page.click("#addBtn")
        page.click("#addNote")
        page.wait_for_selector("#mBody")
        type_body(page, "Vielen Dank, der Laptop startet wieder.")
        shot(page, "06_add_note_form")
        page.click("#mSend")
        page.wait_for_selector(".modal", state="detached")
        page.wait_for_selector(".jcard.note")
        page.wait_for_timeout(1000)
        page.locator(".jcard.note").first.scroll_into_view_if_needed()
        shot(page, "06b_note_in_activity_history")

        # 7. translate the note: the globe opens the note record, Translate runs from its toolbar
        page.locator(".jcard.note [data-jopen]").first.click()
        page.wait_for_selector("#jrTranslate")
        page.click("#jrTranslate")
        page.wait_for_selector("#tdGo")
        page.click("#tdGo")
        page.wait_for_selector(".modal", state="detached")
        page.wait_for_selector(".tr-card")
        shot(page, "07_note_translated")
        page.goto(f"/#/incident/{rid}")

        # 8. customer-visible note translated before saving, with preview
        page.click("#addBtn")
        page.click("#addNote")
        page.wait_for_selector("#mBody")
        page.check("input[name=mVis][value=customer]")
        page.check("#mTr")
        type_body(page, DE_LAPTOP_REPLY)
        page.click("#mPrev")
        page.wait_for_selector("#mTrText")
        page.click("#mBack")
        page.wait_for_selector(".back")
        shot(page, "08_customer_visible_note_preview", full=True)
        page.click("#mSend")
        page.wait_for_selector(".modal", state="detached")
        page.wait_for_timeout(1500)
        page.locator(".jcard.note .badge-out").first.scroll_into_view_if_needed()
        shot(page, "08b_customer_visible_note_saved")

        # 9. Translation Log filtered by Journal.Notes
        page.goto("/#/admin/log")
        page.wait_for_selector("#lf [data-f=obj]")
        page.select_option("#lf [data-f=obj]", "Journal.Notes")
        page.wait_for_timeout(2000)
        shot(page, "09_log_filtered_journal_notes")

        # 6c. Retry send on a failed outgoing email (Bug 6)
        down = stack["mail"] / "DOWN"
        down.write_text("1")
        try:
            pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": "Kind regards", "target_lang": "de"}).json()
            dr = console.get(f"/api/email/draft/incident/{rid}").json()
            console.post(f"/api/email/send/incident/{rid}", json={"to": dr["to"], "subject": dr["subject"], "body": "Kind regards",
                         "translate": True, "translated_text": pv["translated_text"], "machine_text": pv["translated_text"],
                         "target_lang": "de", "source_lang": "en", "engine": pv["engine"]})
        finally:
            down.unlink()
        page.goto(f"/#/incident/{rid}")
        page.wait_for_selector("[data-retry]")
        page.locator("[data-retry]").first.scroll_into_view_if_needed()
        shot(page, "10_failed_email_retry_button")
        page.locator("[data-retry]").first.click()
        page.wait_for_selector(".toast")
        page.wait_for_timeout(2500)
        shot(page, "10b_retry_sent")
        browser.close()
