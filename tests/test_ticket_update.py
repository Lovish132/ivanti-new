"""Service Requests created from email + edited tickets (re-translation, outdated, quick edits)."""
import time

import httpx
import pytest

from .conftest import WAIT

ODATA_KEY = {"Authorization": "rest_api_key=mock-ivanti-key-change-me"}
EDITED = ("Hallo,\n\nich benötige zwei neue Laptops für zwei neue Kolleginnen.\n"
          "Sie beginnen am 11. Januar in der Buchhaltung.\n\nDanke,\nAnna Schmidt")


def _mail(console, sample_id):
    s = next(x for x in console.samples()["samples"] if x["id"] == sample_id)
    tid = console.post("/api/ui/mailbox/send", json={"from_address": s["from"], "to_address": s["to"],
                                                     "subject": s["subject"], "body": s["body"]}).json()["trace_id"]
    return console.wait_listener(tid)


def _settled(trs):
    return len(trs) >= 2 and all(t["status"] != "pending" for t in trs)


@pytest.fixture()
def sr(console):
    old = console.settings()
    res = _mail(console, "de-request")
    console.wait_translations(res["incident_rec_id"], _settled, "servicereq")
    yield res["incident_rec_id"]
    console.put_settings(auto_retranslate_on_update=old["auto_retranslate_on_update"])


def _patch(console, rid, **f):
    return console.c.patch(f"/api/ui/tickets/servicereq/{rid}", json=f)


def _cur(d, field, lang="en"):
    return [t for t in d["translations"] if t["source_field"] == field and t["target_lang"] == lang and not t["superseded"]]


def _calls(console, rid):
    return [r for r in console.log_rows(rid) if r["operation"].startswith("translate")]


def _idle(console, rid):
    """Give a (wrongly) started workflow time to show up."""
    time.sleep(1.5)
    return console.ticket(rid, "servicereq")


# ---------------------------------------------------------------- creating Service Requests
def test_email_to_request_address_creates_translated_service_request(console):
    n = len(console.get("/api/ui/tickets/incident").json())
    res = _mail(console, "de-request")
    assert res["created"] and res["ticket_obj"] == "servicereq" and res["ticket_label"] == "Service Request"
    d = console.wait_translations(res["incident_rec_id"], _settled, "servicereq")
    assert d["ticket"]["status"] == "Submitted" and d["ticket"]["source"] == "Email"
    assert _cur(d, "Subject")[0]["translated_text"] == "New laptop for new colleague"
    assert d["translation_summary"] == {"status": "done", "badge": "DE→EN", "count": 2}
    assert len(d["journal"]) == 1
    assert len(console.get("/api/ui/tickets/incident").json()) == n


def test_other_address_still_creates_incident(console):
    assert _mail(console, "es-printer")["ticket_obj"] == "incident"


def test_reply_sent_to_request_address_stays_on_its_incident(console):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    d = console.samples()
    tid = console.post("/api/ui/mailbox/send", json={"from_address": d["samples"][0]["from"], "subject": f"RE: [Incident #{num}]",
                       "to_address": f"Requests <{d['service_request_address'].upper()}>", "body": "Danke"}).json()["trace_id"]
    res = console.wait_listener(tid)
    assert res["incident_rec_id"] == rid and res["ticket_obj"] == "incident"


# ---------------------------------------------------------------- on update, automatic
def test_edit_description_retranslates_only_description(console, sr):
    before = console.ticket(sr, "servicereq")
    r = _patch(console, sr, symptom=EDITED).json()
    assert r["changed"] == r["retranslate"] == ["Symptom"]
    d = console.wait_translations(sr, lambda t: len(t) == 3 and _settled(t), "servicereq")
    assert d["ticket"]["symptom"] == EDITED
    new, = _cur(d, "Symptom")
    assert "two new laptops for two new colleagues" in new["translated_text"]
    assert new["requested_by"] == "System (update)" and not new["outdated"]
    old = next(t for t in d["translations"] if t["superseded"])
    assert old["original_text"] == before["ticket"]["symptom"]           # old translation keeps its own original
    assert _cur(d, "Subject") == _cur(before, "Subject")
    upd = [x for x in console.log_rows(sr) if x["flow"] == "on_update"]
    assert sorted(x["operation"] for x in upd) == ["detect", "translate"]


def test_status_change_and_unchanged_save_make_no_call(console, sr, stack):
    n = len(_calls(console, sr))
    t = console.ticket(sr, "servicereq")["ticket"]
    r = httpx.patch(f"{stack['mi']}/api/odata/businessobject/servicereqs('{sr}')", headers=ODATA_KEY,
                    json={"Status": "Active", "Owner": "Priya Nair"}, timeout=WAIT)
    assert r.status_code == 200
    assert _patch(console, sr, subject=t["subject"], symptom=t["symptom"]).json()["changed"] == []
    assert _patch(console, sr, symptom=t["symptom"] + "\n\n").json()["retranslate"] == []      # whitespace only
    d = _idle(console, sr)
    assert len(d["translations"]) == 2 and not any(x["outdated"] for x in d["translations"])
    assert len(_calls(console, sr)) == n


def test_edit_through_rest_api_also_retranslates(console, sr, stack):
    httpx.patch(f"{stack['mi']}/api/odata/businessobject/servicereqs('{sr}')", headers=ODATA_KEY,
                json={"Symptom": EDITED}, timeout=WAIT).raise_for_status()
    d = console.wait_translations(sr, lambda t: len(t) == 3 and _settled(t), "servicereq")
    assert "two new laptops" in _cur(d, "Symptom")[0]["translated_text"]


def test_quick_edits_keep_only_the_latest_text(console, sr):
    for i in range(4):
        assert _patch(console, sr, symptom=f"Das ist nicht die Version {i}.").status_code == 200
    _patch(console, sr, symptom=EDITED)
    d = console.wait_translations(sr, lambda t: _settled(t) and any("two new laptops" in (x["translated_text"] or "") for x in t),
                                  "servicereq")
    d = _idle(console, sr)
    cur, = _cur(d, "Symptom")
    assert "two new laptops" in cur["translated_text"] and d["translation_summary"]["status"] == "done"


def test_edit_while_first_translation_is_running(console):
    rid = _mail(console, "de-request")["incident_rec_id"]
    _patch(console, rid, symptom=EDITED)                                    # inbound run may still be pending
    console.wait_translations(rid, lambda t: _settled(t) and any("two new laptops" in (x["translated_text"] or "") for x in t),
                              "servicereq")
    cur, = _cur(_idle(console, rid), "Symptom")
    assert "two new laptops" in cur["translated_text"]


def test_text_changed_to_english_is_skipped(console, sr):
    _patch(console, sr, symptom="Hello, we have to cancel this request, thanks for the help and please close it.")
    d = console.wait_translations(sr, lambda t: len(t) == 3 and _settled(t), "servicereq")
    cur, = _cur(d, "Symptom")
    assert cur["status"] == "skipped" and cur["source_lang"] == "en"
    draft = console.get(f"/api/email/draft/servicereq/{sr}").json()
    assert draft["target_lang"] == "de"                                     # the reply still goes out in German


def test_service_down_keeps_the_edit_then_button_recovers(console, sr):
    console.set_down(True)
    _patch(console, sr, symptom=EDITED)
    d = console.wait_translations(sr, lambda t: any(x["status"] == "failed" for x in t), "servicereq")
    assert d["ticket"]["symptom"] == EDITED and d["translation_summary"]["status"] == "failed"
    console.set_down(False)
    r = console.post(f"/api/actions/translate/servicereq/{sr}", json={"target_lang": "en", "force": True,
                     "fields": [{"obj": "servicereq", "rec_id": sr, "field": "Symptom"}]}).json()
    assert r["status"] == "done"
    assert "two new laptops" in _cur(console.ticket(sr, "servicereq"), "Symptom")[0]["translated_text"]


# ---------------------------------------------------------------- setting OFF + the button
def test_setting_off_marks_outdated_and_button_translates_updated_text(console, sr):
    console.put_settings(auto_retranslate_on_update=False)
    n = len(_calls(console, sr))
    assert _patch(console, sr, symptom=EDITED).json()["retranslate"] == []
    d = _idle(console, sr)
    assert len(_calls(console, sr)) == n
    assert _cur(d, "Symptom")[0]["outdated"] and not _cur(d, "Subject")[0]["outdated"]
    assert d["translation_summary"]["status"] == "outdated"
    row = next(x for x in console.get("/api/ui/tickets/servicereq").json() if x["rec_id"] == sr)
    assert row["translation"]["status"] == "outdated"
    body = {"target_lang": "en", "fields": [{"obj": "servicereq", "rec_id": sr, "field": "Symptom"}]}
    assert console.post(f"/api/actions/translate/servicereq/{sr}", json=body).json()["reused"] == 0
    d = console.ticket(sr, "servicereq")
    cur, = _cur(d, "Symptom")
    assert "two new laptops" in cur["translated_text"] and not cur["outdated"]
    assert d["translation_summary"]["status"] == "done"
    assert console.post(f"/api/actions/translate/servicereq/{sr}", json=body).json()["reused"] == 1   # no second call


def test_other_language_becomes_outdated_not_retranslated(console, sr):
    f = [{"obj": "servicereq", "rec_id": sr, "field": "Symptom"}]
    console.post(f"/api/actions/translate/servicereq/{sr}", json={"target_lang": "it", "fields": f})
    _patch(console, sr, symptom=EDITED)
    d = console.wait_translations(sr, lambda t: len(t) == 4 and _settled(t), "servicereq")
    assert _cur(d, "Symptom", "it")[0]["outdated"] and not _cur(d, "Symptom", "en")[0]["outdated"]


def test_edit_needs_analyst_role_and_text(console, sr):
    assert _patch(console, sr, subject="  ").status_code == 400
    console.login("Anna Schmidt")
    assert _patch(console, sr, subject="Neu").status_code == 403
    console.login("Service Desk")


# ---------------------------------------------------------------- browser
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
    pg.set_default_timeout(60_000)
    yield pg
    ctx.close()


@pytest.mark.ui
def test_ui_edit_save_and_translate_updated_text(page, console, sr):
    page.goto(f"/ui/console.html#/servicereq/{sr}")
    page.wait_for_selector(".tr-chip.done")
    page.click("#recEdit")
    assert "ich benötige einen neuen Laptop" in page.input_value("[data-ed=symptom]")    # original, not translation
    page.fill("[data-ed=symptom]", EDITED)
    page.wait_for_timeout(4500)                                                             # auto-refresh must not wipe it
    assert page.input_value("[data-ed=symptom]") == EDITED
    page.click("#recSave")
    page.wait_for_function("document.querySelector('.fbox.multi.tr-on')?.innerText.includes('two new laptops')")
    assert page.locator("#qaUpdated").count() == 0
    console.put_settings(auto_retranslate_on_update=False)
    page.click("#recEdit")
    page.fill("[data-ed=subject]", "Laptop startet nicht nach Windows-Update")
    page.click("#recSave")
    page.wait_for_selector(".tr-chip.outdated")
    page.click("#qaUpdated")
    page.wait_for_function("document.querySelector('.fbox.lookup.tr-on')?.innerText.includes('Laptop does not start')")
    assert page.locator(".tr-chip.outdated").count() == 0
