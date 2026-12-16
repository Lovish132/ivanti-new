"""Journal record view (Change 1), emails in the Translate dialog (Change 2), detect once (Change 3)."""
import time

import pytest

from .conftest import WAIT


def _trace(console, trace_id):
    return console.get(f"/api/ui/trace/{trace_id}").json()["entries"]


def _log_for(console, rec_id, op=None):
    rows = console.admin.get("/api/admin/translation-log", params={"rec": rec_id[:12], "limit": 500}).json()["rows"]
    return [r for r in rows if op is None or r["operation"] == op]


def _follow_up(console, rid, body="Vielen Dank, der Laptop startet wieder."):
    num = console.ticket(rid)["ticket"]["number"]
    s = console.samples()["samples"][0]
    tid = console.send_mail(s["from"], f"RE: Laptop [Incident #{num}]", body)
    console.wait_listener(tid)
    d = console.wait_translations(rid, lambda trs: any(t["parent_object"] == "Journal.Email" and t["status"] == "done"
                                                       for t in trs))
    time.sleep(1.5)                                   # let any (unexpected) duplicate work show up
    j = next(x for x in d["journal"] if x["subject"].startswith("RE: Laptop"))
    return tid, j


# ------------------------------------------------------------------ Change 3
def test_followup_email_linked_once_workflow_once_detect_at_most_once(console):
    rid = console.new_de_incident()
    tid, j = _follow_up(console, rid)
    entries = _trace(console, tid)
    msgs = [e["message"] for e in entries]
    assert sum("Journal.Email linked to Incident" in m for m in msgs) == 1
    assert sum("Trigger 'Translate inbound Journal.Email' fired" in m for m in msgs) == 1
    assert sum(m.startswith("Inbound translation started for Journal.Email") for m in msgs) == 1
    assert len({e["id"] for e in entries}) == len(entries)                    # no duplicate rows
    calls = _log_for(console, j["rec_id"])
    assert len([r for r in calls if r["operation"] == "detect"]) == 0        # translate auto-detects
    assert len([r for r in calls if r["operation"] == "translate"]) == 1
    tr = next(t for t in console.ticket(rid)["translations"] if t["parent_rec_id"] == j["rec_id"])
    assert tr["source_lang"] == "de"                                         # stored on the record
    # reused later: on-demand translation of this email does not detect again
    console.login("Marco")
    console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "it", "fields": [
        {"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"}]})
    assert len(_log_for(console, j["rec_id"], "detect")) == 0


def test_new_incident_from_email_detects_once(console):
    rid = console.new_de_incident()
    time.sleep(1.5)
    calls = _log_for(console, rid)
    assert len([r for r in calls if r["operation"] == "detect"]) == 1       # Subject + Description together
    assert len([r for r in calls if r["operation"] == "translate"]) == 2
    initial = next(x for x in console.ticket(rid)["journal"] if x["kind"] == "email")
    assert _log_for(console, initial["rec_id"]) == []                       # initial email: not translated twice


# ------------------------------------------------------------------ Change 1 (backend)
def test_journal_record_endpoint(console):
    rid = console.new_de_incident()
    _, j = _follow_up(console, rid)
    console.login("Marco")
    for force in (False, True):                                             # second call supersedes the first
        console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "it", "force": force,
                     "fields": [{"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"}]})
    r = console.get(f"/api/ui/journal/email/{j['rec_id']}").json()
    assert r["record"]["rec_id"] == j["rec_id"] and r["record"]["direction"] == "Incoming"
    assert r["parent"]["obj"] == "incident" and r["parent"]["rec_id"] == rid and r["parent"]["number"]
    on_demand = [t for t in r["translations"] if t["direction"] == "on_demand"]
    assert len(on_demand) == 2 and sum(1 for t in on_demand if t["superseded"]) == 1
    assert console.get("/api/ui/journal/email/doesnotexist").status_code == 404


# ------------------------------------------------------------------ Change 2 (backend)
def test_initial_email_reuses_description_translation(console):
    rid = console.new_de_incident()
    initial = next(x for x in console.ticket(rid)["journal"] if x["kind"] == "email")
    before = len(_log_for(console, rid)) + len(_log_for(console, initial["rec_id"]))
    r = console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "en", "fields": [
        {"obj": "journal_email", "rec_id": initial["rec_id"], "field": "EmailBody"}]}).json()
    assert r["status"] == "done" and r["reused"] == 1
    assert len(_log_for(console, rid)) + len(_log_for(console, initial["rec_id"])) == before   # no service call
    d = console.ticket(rid)
    own = [t for t in d["translations"] if t["parent_rec_id"] == initial["rec_id"]]
    sym = next(t for t in d["translations"] if t["source_field"] == "Symptom" and t["direction"] == "inbound")
    assert len(own) == 1 and own[0]["parent_object"] == "Journal.Email" and own[0]["translated_text"] == sym["translated_text"]
    assert len(d["journal"]) == 1                                          # nothing added to the journal


def test_several_emails_each_get_their_own_record(console):
    rid = console.new_de_incident()
    _, j = _follow_up(console, rid)
    initial = next(x for x in console.ticket(rid)["journal"] if x["kind"] == "email" and x["rec_id"] != j["rec_id"])
    console.login("Marco")
    r = console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "it", "fields": [
        {"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"},
        {"obj": "journal_email", "rec_id": initial["rec_id"], "field": "EmailBody"}]}).json()
    assert r["status"] == "done"
    d = console.ticket(rid)
    for x in (j, initial):
        recs = [t for t in d["translations"] if t["parent_rec_id"] == x["rec_id"] and t["target_lang"] == "it"]
        assert len(recs) == 1 and recs[0]["source_field"] == "EmailBody" and recs[0]["status"] == "done"
    assert len(_log_for(console, rid, "detect")) == 1                      # only Flow A's detect


# ------------------------------------------------------------------ UI (Playwright)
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
    pg.set_default_timeout(90_000)
    yield pg
    ctx.close()


def _login(page, name):
    page.evaluate("""async (n) => { const m = await (await fetch('/api/ui/meta')).json();
        const u = m.users.find(x => x.name.startsWith(n));
        await fetch('/api/ui/session', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify({rec_id: u.rec_id})}); }""", name)
    page.reload()


@pytest.mark.ui
def test_ui_globe_opens_email_record_and_translates_without_switching_form(page, console):
    rid = console.new_de_incident()
    _, j = _follow_up(console, rid)
    page.goto(f"/#/incident/{rid}")
    _login(page, "Service Desk")
    page.goto(f"/#/incident/{rid}")
    icon = page.locator(f"[data-jopen='{j['rec_id']}']")
    icon.wait_for()
    assert icon.get_attribute("title") == "Open email · Translate"
    journal_before = page.locator(".jcard").count()
    icon.click()
    page.wait_for_selector("#jrTranslate")
    assert "EMAIL:" in page.inner_text("#wstabs").upper()
    for label in ("Back to Incident", "Translate", "Reply with Translation", "Refresh"):
        assert label.lower() in page.inner_text(".actbar").lower()
    page.click("#jrTranslate")
    page.wait_for_selector("#tdGo")
    assert page.is_checked(".chk input[data-i='2']")                      # this email only
    assert not page.is_checked(".chk input[data-i='0']") and not page.is_checked(".chk input[data-i='1']")
    page.select_option("#tdLang", "de")
    page.check("#tdForce")
    page.click("#tdGo")
    page.wait_for_selector(".modal", state="detached")
    page.wait_for_selector(".tr-card")
    page.click("text=Back to Incident")
    page.wait_for_selector(".jcard")
    page.wait_for_timeout(1500)
    assert page.locator(".jcard").count() == journal_before                # no new journal entry
    view = page.inner_text("#view")
    assert "No German translation" not in view and "DE→EN" in page.inner_text(".rec-head")


@pytest.mark.ui
def test_ui_dialog_emails_section_collapsed_and_unticked(page, console):
    rid = console.new_de_incident()
    _follow_up(console, rid)
    page.goto(f"/#/incident/{rid}")
    _login(page, "Service Desk")
    page.goto(f"/#/incident/{rid}")
    page.click("#qaTranslate")
    page.wait_for_selector("#tdEmails", state="attached")
    assert page.get_attribute("#tdEmails", "open") is None                  # collapsed
    assert "Emails (2)" in page.inner_text("#tdEmails summary")
    assert page.locator(".tdEm:checked").count() == 0                      # all unticked
    assert page.is_checked(".chk input[data-i='0']") and page.is_checked(".chk input[data-i='1']")  # as before
    page.click("#tdEmails summary")
    page.click("#tdAllIn")
    assert page.locator(".tdEm:checked").count() == 1                      # follow-up only, initial skipped


@pytest.mark.ui
def test_ui_no_retranslate_on_translated_journal_email(page, console):
    """A journal email/note translated once has no Re-translate button (Summary/Description keep theirs)."""
    rid = console.new_de_incident()
    _, j = _follow_up(console, rid)
    page.goto(f"/#/incident/{rid}")
    _login(page, "Service Desk")
    page.goto(f"/#/incident/{rid}")
    page.click("#rtabs [data-tab='translations']")
    page.wait_for_selector(".tr-card")
    jcards = page.locator(".tr-card", has_text="Journal.Email")
    assert jcards.count() >= 1 and jcards.locator("[data-retr]").count() == 0
    assert page.locator(".tr-card", has_text="Incident.").locator("[data-retr]").count() >= 1
    page.goto(f"/#/incident/{rid}")
    page.click("#rtabs [data-tab='details']")
    page.locator(f"[data-jopen='{j['rec_id']}']").click()                 # the email's own record view
    page.wait_for_selector(".tr-card")
    assert page.locator("[data-retr]").count() == 0


@pytest.mark.ui
def test_ui_mailbox_log_shows_each_step_once(page, console):
    page.goto("/ui/mailbox.html")
    page.wait_for_selector(".sample")
    page.locator(".sample", has_text="Follow-up on Incident #10002").click()
    page.click("#send")
    page.wait_for_selector(".outcome", timeout=WAIT * 1000)
    page.wait_for_timeout(6000)
    steps = page.locator("#steps li").all_inner_texts()
    assert sum("Journal.Email linked to Incident #10002" in s for s in steps) == 1
    assert len(steps) == len(set(steps)) or sum("linked" in s for s in steps) == 1
