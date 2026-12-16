"""Tests for the bug fixes (1-6) and the notes feature."""
import email
import email.policy
import threading
import time
from pathlib import Path

import httpx

from .conftest import API_KEY, DE_LAPTOP_REPLY, ROOT, TS_20S_URL, TS_SLOW_URL, TS_URL, WAIT, Console

NOTE_DE = "Vielen Dank, der Laptop startet wieder."


def _calls(console, rec_id, flow=None, op=None, obj=None):
    rows = console.log_rows(rec_id)
    return [r for r in rows if (flow is None or r["flow"] == flow) and (op is None or r["operation"] == op)
            and (obj is None or r["parent_object"] == obj)]


def _translate(client, rid, lang, fields, force=False, obj="incident"):
    return client.post(f"/api/actions/translate/{obj}/{rid}", json={
        "target_lang": lang, "force": force,
        "fields": [{"obj": o, "rec_id": r, "field": f} for (o, r, f) in fields]}).json()


def _send_reply(console, rid, target, text=DE_LAPTOP_REPLY):
    pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": text, "target_lang": target}).json()
    dr = console.get(f"/api/email/draft/incident/{rid}").json()
    return console.post(f"/api/email/send/incident/{rid}", json={
        "to": dr["to"], "subject": dr["subject"], "body": text, "translate": True,
        "translated_text": pv["translated_text"], "machine_text": pv["translated_text"], "target_lang": target,
        "source_lang": pv["source_lang"], "engine": pv["engine"]}).json()


# ------------------------------------------------------------------ Bug 1
def test_bug1_badge_is_the_tickets_language(console):
    rid = console.new_de_incident()
    # Re-translate the inbound field (supersedes the inbound records) + replies EN->DE and EN->PT
    _translate(console, rid, "en", [("incident", rid, "Subject")], force=True)
    assert _send_reply(console, rid, "de")["send_status"] == "Sent"
    assert _send_reply(console, rid, "pt")["translated"]
    assert console.ticket(rid)["translation_summary"]["badge"] == "DE→EN"
    row = next(r for r in console.get("/api/ui/tickets/incident").json() if r["rec_id"] == rid)
    assert row["translation"]["badge"] == "DE→EN"


def test_bug1_not_needed_ticket_shows_language_only(console):
    emma = next(u for u in console.get("/api/ui/people").json() if u["display_name"] == "Emma Johnson")
    res = console.wait_listener(console.send_mail(emma["email"], "Keyboard not working",
                                                  "Hello, my keyboard is not working since this morning. Please help. Thanks"))
    rid = res["incident_rec_id"]
    console.wait_translations(rid, lambda trs: len(trs) >= 2 and all(t["status"] != "pending" for t in trs))
    assert console.ticket(rid)["translation_summary"]["badge"] == "EN"


# ------------------------------------------------------------------ Bug 2
def test_bug2_request_timeout_enforced(console):
    rid = console.new_de_incident()
    a = console.admin
    wsc = next(e for e in a.get("/api/admin/wsc").json()["environments"] if e["env"] == "Dev")
    old = console.put_settings(request_timeout_seconds=1)
    a.put("/api/admin/wsc/Dev", json={"base_url": TS_SLOW_URL, "auth_header": wsc["auth_header"],
                                      "timeout_seconds": wsc["timeout_seconds"], "retries": wsc["retries"]})
    try:
        t0 = time.time()
        r = _translate(console, rid, "it", [("incident", rid, "Subject")])
        took = time.time() - t0
        assert r["status"] == "failed" and r["error_code"] == "WSC_TIMEOUT"
        assert took < 10, f"took {took:.1f}s"
        row = _calls(console, rid, flow="on_demand", op="translate")[0]
        assert row["status"] == "failed" and row["error_code"] == "WSC_TIMEOUT"
        # 1 s deadline: failed (never "ok") and reported right away - the slow service would
        # only answer after its own 2 s engine timeout.
        assert row["latency_ms"] < 2000
        c = console.post(f"/api/email/preview/incident/{rid}", json={"text": "Kind regards", "target_lang": "de"})
        assert c.status_code == 503 and c.json()["detail"]["code"] == "WSC_TIMEOUT"
    finally:
        a.put("/api/admin/wsc/Dev", json={"base_url": TS_URL, "auth_header": wsc["auth_header"],
                                          "timeout_seconds": wsc["timeout_seconds"], "retries": wsc["retries"]})
        console.put_settings(request_timeout_seconds=old["request_timeout_seconds"])


# ------------------------------------------------------------------ Bug 3
def _twice(base, user, path, body):
    out = []

    def go():
        c = Console(base)
        c.login(user)
        out.append(c.post(path, json=body).json())
    ts = [threading.Thread(target=go) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def test_bug3_double_click_and_cache_count_service_calls(console, stack):
    rid = console.new_de_incident()
    fields = [{"obj": "incident", "rec_id": rid, "field": f} for f in ("Subject", "Symptom")]
    res = _twice(stack["mi"], "Marco", f"/api/actions/translate/incident/{rid}", {"target_lang": "fr", "fields": fields})
    assert all(r["status"] == "done" for r in res)
    assert len(_calls(console, rid, "on_demand", "translate")) == 2          # one per field, not four
    assert len(_calls(console, rid, "on_demand", "detect")) == 0             # language known from Flow A
    # cache: same request again -> no service call at all
    assert _translate(console, rid, "fr", [("incident", rid, "Subject"), ("incident", rid, "Symptom")])["reused"] == 2
    assert len(_calls(console, rid, "on_demand")) == 2
    # double click on Re-translate -> still one call per field
    _twice(stack["mi"], "Marco", f"/api/actions/translate/incident/{rid}",
           {"target_lang": "fr", "force": True, "fields": fields[:1]})
    assert len(_calls(console, rid, "on_demand", "translate")) == 3
    # preview: same text twice -> one call; Re-translate (force) -> a new call
    for _ in range(2):
        assert console.post(f"/api/email/preview/incident/{rid}", json={"text": DE_LAPTOP_REPLY + " ", "target_lang": "fr"}).status_code == 200
    assert len(_calls(console, rid, "outbound", "translate")) == 1
    console.post(f"/api/email/preview/incident/{rid}", json={"text": DE_LAPTOP_REPLY + " ", "target_lang": "fr", "force": True})
    assert len(_calls(console, rid, "outbound", "translate")) == 2


# ------------------------------------------------------------------ Bug 5
def test_bug5_llm_output_cleanup():
    import sys
    sys.path.insert(0, str(ROOT / "translation-service"))
    from app.engines.grok import _clean_output     # noqa: E402
    src = "Hello Hans,\n\nKind regards\nService Desk"
    want = "Olá Hans,\n\nAtenciosamente\nService Desk"
    assert _clean_output("'" + want, src) == want                       # stray leading quote (the PT reply)
    assert _clean_output('"' + want + '"', src) == want
    assert _clean_output("Here is the translation:\n" + want, src) == want
    assert _clean_output("```\n" + want + "\n```", src) == want
    assert _clean_output("Olá, it's fine\nService Desk", src) == "Olá, it's fine\nService Desk"   # content kept
    assert _clean_output('"Zitat"', '"Quote"') == '"Zitat"'              # source itself quoted: kept


# ------------------------------------------------------------------ Bug 6
def test_bug6_retry_send_after_smtp_down(console, stack):
    rid = console.new_de_incident()
    down = stack["mail"] / "DOWN"
    down.write_text("1")
    try:
        sent = _send_reply(console, rid, "de")
    finally:
        down.unlink()
    assert sent["send_status"] == "Failed"
    calls = len(console.log_rows(rid))
    before = len(list(stack["mail"].glob("*.eml")))
    r = console.post(f"/api/email/retry/incident/{rid}/{sent['journal_rec_id']}").json()
    assert r["send_status"] == "Sent"
    assert len(console.log_rows(rid)) == calls                               # no new translation call
    mail = sorted(stack["mail"].glob("*.eml"))
    assert len(mail) == before + 1
    body = email.message_from_bytes(mail[-1].read_bytes(), policy=email.policy.default).get_body(("plain",)).get_content()
    assert "Vielen Dank" in body
    # a successful email cannot be "retried"
    assert console.post(f"/api/email/retry/incident/{rid}/{sent['journal_rec_id']}").status_code == 409


# ------------------------------------------------------------------ Notes
def _note(console, rid, body, visible=False, obj="incident", **extra):
    return console.post(f"/api/notes/{obj}/{rid}", json={"body": body, "customer_visible": visible, **extra})


def test_notes_internal_note_not_translated(console):
    rid = console.new_de_incident()
    r = _note(console, rid, "Checked the BIOS, waiting for the user.", translate=True)   # translate ignored
    assert r.status_code == 200 and r.json()["translated"] is False and r.json()["customer_visible"] is False
    d = console.ticket(rid)
    n = next(j for j in d["journal"] if j["kind"] == "note")
    assert n["customer_visible"] in (False, None) and n["body"].startswith("Checked the BIOS")
    assert not [t for t in d["translations"] if t["parent_rec_id"] == n["rec_id"]]


def test_notes_on_demand_translation_and_log(console):
    rid = console.new_de_incident()
    nid = _note(console, rid, NOTE_DE).json()["note_rec_id"]
    r = _translate(console, rid, "en", [("journal_note", nid, "NotesBody")])
    assert r["status"] == "done"
    tr = next(t for t in console.ticket(rid)["translations"] if t["parent_rec_id"] == nid)
    assert tr["parent_object"] == "Journal.Notes" and tr["source_field"] == "NotesBody"
    assert tr["direction"] == "on_demand" and tr["translated_text"] == "Thank you, the laptop starts again."
    assert next(j for j in console.ticket(rid)["journal"] if j["rec_id"] == nid)["body"] == NOTE_DE   # original kept
    rows = [r for r in console.admin.get("/api/admin/translation-log", params={"obj": "Journal.Notes"}).json()["rows"]
            if r["parent_rec_id"] == nid]
    assert rows and all(r["flow"] == "on_demand" for r in rows)
    assert "Journal.Notes" in console.admin.get("/api/admin/translation-log").json()["facets"]["parent_object"]


def test_notes_customer_visible_translated_with_preview(console):
    # own text: an identical earlier preview would (correctly) be served from the cache without a log row
    text = DE_LAPTOP_REPLY.replace("Kind regards",
                                   "If it still does not start, we will replace the device today.\n\nKind regards")
    rid = console.new_de_incident()
    dr = console.get(f"/api/notes/draft/incident/{rid}").json()
    assert dr["translation_available"] and dr["target_lang"] == "de" and "customer profile" in dr["target_reason"]
    pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": text, "target_lang": "de",
                                                                    "log_object": "journal_note"}).json()
    assert pv["cached"] is False
    r = _note(console, rid, text, visible=True, translate=True, translated_text=pv["translated_text"],
              machine_text=pv["translated_text"], target_lang="de", source_lang="en", engine=pv["engine"]).json()
    assert r["translated"] and r["sent_lang"] == "de"
    d = console.ticket(rid)
    n = next(j for j in d["journal"] if j["rec_id"] == r["note_rec_id"])
    assert n["customer_visible"] is True and "Vielen Dank für Ihre Nachricht" in n["body"] and "automatisch" in n["body"]
    tr = next(t for t in d["translations"] if t["parent_rec_id"] == r["note_rec_id"])
    assert tr["direction"] == "outbound" and tr["parent_object"] == "Journal.Notes" and tr["source_text"] == text
    log = console.admin.get("/api/admin/translation-log", params={"obj": "Journal.Notes", "flow": "outbound"}).json()["rows"]
    assert any(x["parent_rec_id"] == rid for x in log)


def test_notes_service_down_saves_untranslated(console):
    rid = console.new_de_incident()
    console.set_down(True)
    try:
        pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": "Kind regards", "target_lang": "de",
                                                                        "log_object": "journal_note"})
        assert pv.status_code == 503
        r = _note(console, rid, "Kind regards", visible=True, translate=True, send_original=True,
                  target_lang="de", error_code=pv.json()["detail"]["code"]).json()
    finally:
        console.set_down(False)
    assert r["saved_untranslated"] and not r["translated"]
    n = next(j for j in console.ticket(rid)["journal"] if j["rec_id"] == r["note_rec_id"])
    assert n["body"] == "Kind regards"


def test_notes_controls_follow_enabled_objects_fields(console):
    rid = console.new_de_incident()
    nid = _note(console, rid, NOTE_DE).json()["note_rec_id"]
    s = console.settings()
    fields = {k: v for k, v in s["enabled_objects_fields"].items() if k != "Journal.Notes"}
    console.put_settings(enabled_objects_fields=fields)
    try:
        assert console.get(f"/api/notes/draft/incident/{rid}").json()["translation_available"] is False
        r = _translate(console, rid, "en", [("journal_note", nid, "NotesBody")])
        assert r["status"] == "skipped"
        assert not [t for t in console.ticket(rid)["translations"] if t["parent_rec_id"] == nid]
    finally:
        console.put_settings(enabled_objects_fields=s["enabled_objects_fields"])


def test_notes_on_service_requests(console):
    sr = console.get("/api/ui/tickets/servicereq").json()[0]["rec_id"]
    r = _note(console, sr, "Internal check done.", obj="servicereq")
    assert r.status_code == 200
    assert any(j["kind"] == "note" and j["rec_id"] == r.json()["note_rec_id"]
               for j in console.ticket(sr, "servicereq")["journal"])


# ------------------------------------------------------------------ follow-up review
def test_timeout_engine_sleeps_20s_service_fails_at_15s():
    """Service side: engine sleeps 20 s, TS_REQUEST_TIMEOUT_SECONDS=15 -> 504 REQUEST_TIMEOUT after ~15 s."""
    t0 = time.time()
    r = httpx.post(f"{TS_20S_URL}/v1/translate", headers={"X-API-Key": API_KEY}, timeout=60,
                   json={"text": "Bitte rufen Sie mich an.", "target_lang": "en", "source_lang": "de"})
    took = time.time() - t0
    assert r.status_code == 504 and r.json()["error"]["code"] == "REQUEST_TIMEOUT"
    assert 14 <= took < 19, f"took {took:.1f}s"


def test_timeout_engine_sleeps_20s_console_fails_at_15s(console):
    """Console side: RequestTimeoutSeconds = 15 (default) against an engine that sleeps 20 s ->
    the call fails after ~15 s with a timeout error, is logged as failed (never ok) and the
    agent gets the usual 'Translation service unavailable - original shown' result."""
    rid = console.new_de_incident()
    a = console.admin
    assert console.settings()["request_timeout_seconds"] == 15
    wsc = next(e for e in a.get("/api/admin/wsc").json()["environments"] if e["env"] == "Dev")
    keep = {"auth_header": wsc["auth_header"], "timeout_seconds": wsc["timeout_seconds"], "retries": wsc["retries"]}
    a.put("/api/admin/wsc/Dev", json={"base_url": TS_20S_URL, **keep})
    try:
        t0 = time.time()
        r = _translate(console, rid, "it", [("incident", rid, "Subject")])
        took = time.time() - t0
        # The console deadline (15 s) and the service's own 15 s limit fire together; either code is a timeout.
        assert r["status"] == "failed" and r["error_code"] in ("WSC_TIMEOUT", "REQUEST_TIMEOUT"), r
        assert 14 <= took < 20, f"took {took:.1f}s"
        row = _calls(console, rid, flow="on_demand", op="translate")[0]
        assert row["status"] == "failed" and row["error_code"] in ("WSC_TIMEOUT", "REQUEST_TIMEOUT")
        assert 14000 <= row["latency_ms"] <= 16500, row["latency_ms"]
        tr = next(t for t in console.ticket(rid)["translations"] if t["direction"] == "on_demand")
        assert tr["status"] == "failed"
    finally:
        a.put("/api/admin/wsc/Dev", json={"base_url": TS_URL, **keep})


def test_async_job_final_state_logged_once(console):
    rid = console.new_de_incident()
    long_text = "\n\n".join([DE_LAPTOP_REPLY] * 16)          # > 2000 chars -> async job
    job = console.post(f"/api/email/preview/incident/{rid}", json={"text": long_text, "target_lang": "de"}).json()
    assert job["status"] == "pending"
    path = f"/api/email/preview/incident/{rid}/job/{job['job_id']}"
    t0 = time.time()
    while console.get(path).json()["status"] != "done" and time.time() - t0 < WAIT:
        time.sleep(0.5)
    # the form polls again after "done" (slow machine / overlapping ticks): still one row
    threads = [threading.Thread(target=lambda: console.get(path)) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(_calls(console, rid, "outbound", "job")) == 1
    assert len(_calls(console, rid, "outbound", "translate_async")) == 1


def test_log_object_is_the_object_that_owns_the_text(console):
    rid = console.new_de_incident()
    # Flow C reply preview -> Journal.Email (record = the ticket; the email does not exist yet)
    console.post(f"/api/email/preview/incident/{rid}", json={"text": "Thank you for your message.", "target_lang": "de"})
    out = _calls(console, rid, "outbound", "translate")
    assert out and all(r["parent_object"] == "Journal.Email" for r in out)
    # Flow B on a journal email -> Journal.Email with the email's RecId; ticket fields stay Incident
    j = next(x for x in console.ticket(rid)["journal"] if x["kind"] == "email")
    _translate(console, rid, "fr", [("journal_email", j["rec_id"], "EmailBody"), ("incident", rid, "Subject")])
    log = console.admin.get("/api/admin/translation-log", params={"flow": "on_demand"}).json()["rows"]
    assert any(r["parent_object"] == "Journal.Email" and r["parent_rec_id"] == j["rec_id"] and r["operation"] == "translate"
               for r in log)
    assert any(r["parent_object"] == "Incident" and r["parent_rec_id"] == rid and r["operation"] == "translate" for r in log)
    filtered = console.admin.get("/api/admin/translation-log", params={"obj": "Journal.Email"}).json()["rows"]
    assert any(r["flow"] == "outbound" and r["parent_rec_id"] == rid for r in filtered)


def test_same_language_is_saved_as_written(console):
    """Target = language already written in: no 'translated automatically' disclaimer, no duplicated original."""
    rid = console.new_de_incident()
    r = _note(console, rid, "Hello\nwelcome John", visible=True, translate=True, translated_text="Hello\nwelcome John",
              machine_text="Hello\nwelcome John", target_lang="en", source_lang="en", engine="mock").json()
    assert r["same_language"] is True and r["translated"] is False
    d = console.ticket(rid)
    n = next(j for j in d["journal"] if j["rec_id"] == r["note_rec_id"])
    assert n["body"] == "Hello\nwelcome John"
    assert not [t for t in d["translations"] if t["parent_rec_id"] == r["note_rec_id"]]
    dr = console.get(f"/api/email/draft/incident/{rid}").json()
    e = console.post(f"/api/email/send/incident/{rid}", json={"to": dr["to"], "subject": dr["subject"], "body": "Kind regards",
                     "translate": True, "translated_text": "Kind regards", "machine_text": "Kind regards",
                     "target_lang": "en", "source_lang": "en", "engine": "mock"}).json()
    assert e["same_language"] is True and e["translated"] is False and e["send_status"] == "Sent"
    sent = next(j for j in console.ticket(rid)["journal"] if j["rec_id"] == e["journal_rec_id"])
    assert sent["body"] == "Kind regards"
