"""Follow-up email threading (Ivanti-style): replies attach to the existing ticket."""
import time

import httpx

from .conftest import WAIT

NEW_TEXT = "Vielen Dank, der Laptop startet wieder."
QUOTED = ("\n\nAm 07.12.2026 schrieb Service Desk <servicedesk@demo-company.example>:\n"
          "> Hello Hans,\n> Please restart the laptop and let us know if the problem persists.\n> Kind regards")
ODATA_KEY = {"Authorization": "rest_api_key=mock-ivanti-key-change-me"}


def _send(console, frm, subject, body, in_reply_to=None):
    d = console.samples()
    tid = console.post("/api/ui/mailbox/send", json={
        "from_address": frm, "to_address": d["service_desk_address"], "subject": subject, "body": body,
        "in_reply_to": in_reply_to, "references": in_reply_to}).json()["trace_id"]
    return tid, console.wait_listener(tid)


def _hans(console):
    return console.samples()["samples"][0]["from"]


def _incident_count(console):
    return len(console.get("/api/ui/tickets/incident").json())


def _trace_text(console, tid):
    return "\n".join(e["message"] for e in console.get(f"/api/ui/trace/{tid}").json()["entries"])


def _journal_translation(console, rid, jid, status=("done",)):
    d = console.wait_translations(rid, lambda trs: any(t["parent_rec_id"] == jid and t["status"] in status for t in trs))
    return next(t for t in d["translations"] if t["parent_rec_id"] == jid)


def _new_journal(console, rid, before_ids):
    return next(j for j in console.ticket(rid)["journal"] if j["kind"] == "email" and j["rec_id"] not in before_ids)


# ------------------------------------------------------------------ 1. subject token
def test_reply_with_ticket_token_attaches_and_keeps_summary(console):
    rid = console.new_de_incident()
    d0 = console.ticket(rid)
    num = d0["ticket"]["number"]
    inbound0 = {t["rec_id"]: t["translated_text"] for t in d0["translations"] if t["direction"] == "inbound"}
    before_ids = {j["rec_id"] for j in d0["journal"]}
    count0 = _incident_count(console)
    tid, res = _send(console, _hans(console), f"RE: [Incident #{num}] Laptop startet nicht nach Windows-Update", NEW_TEXT + QUOTED)
    assert res["incident_rec_id"] == rid and not res.get("created")
    assert _incident_count(console) == count0                                # no new incident
    d1 = console.ticket(rid)
    assert len(d1["journal"]) == len(d0["journal"]) + 1
    assert d1["ticket"]["subject"] == d0["ticket"]["subject"] and d1["ticket"]["symptom"] == d0["ticket"]["symptom"]
    assert {t["rec_id"]: t["translated_text"] for t in d1["translations"] if t["direction"] == "inbound"
            and t["rec_id"] in inbound0} == inbound0                         # Summary/Description translations untouched
    assert "Threading: matched via subject" in _trace_text(console, tid)
    log = console.admin.get("/api/admin/translation-log", params={"rec": rid[:12]}).json()["rows"]
    assert any(r["operation"] == "thread_match" for r in log)
    j = _new_journal(console, rid, before_ids)
    assert j["direction"] == "Incoming" and j["body"] == NEW_TEXT + QUOTED      # full raw body stored


# ------------------------------------------------------------------ 2. In-Reply-To header
def test_in_reply_to_header_attaches_even_if_subject_edited(console):
    rid = console.new_de_incident()
    dr = console.get(f"/api/email/draft/incident/{rid}").json()
    sent = console.post(f"/api/email/send/incident/{rid}", json={"to": dr["to"], "subject": dr["subject"],
                        "body": "Kind regards", "translate": False}).json()
    out = console.get(f"/api/ui/journal/email/{sent['journal_rec_id']}").json()["record"]
    assert out["message_id"] and out["message_id"].startswith("<")
    count0 = _incident_count(console)
    tid, res = _send(console, _hans(console), "Danke schön", NEW_TEXT, in_reply_to=out["message_id"])
    assert res["incident_rec_id"] == rid and not res.get("created")
    assert _incident_count(console) == count0
    assert "matched via header" in _trace_text(console, tid)


# ------------------------------------------------------------------ 3 + 4. no match -> new incident
def test_reference_to_missing_ticket_creates_new_incident(console):
    count0 = _incident_count(console)
    tid, res = _send(console, _hans(console), "RE: [Incident #99999] Drucker", "Mein Drucker druckt nicht.")
    assert res.get("created") is True
    assert _incident_count(console) == count0 + 1
    assert "no match → created Incident #" in _trace_text(console, tid)


def test_fresh_email_creates_new_incident(console):
    count0 = _incident_count(console)
    _, res = _send(console, _hans(console), "Neues Problem mit dem Drucker", "Mein Drucker druckt nicht.")
    assert res.get("created") is True and _incident_count(console) == count0 + 1


# ------------------------------------------------------------------ 5. quoted history
def test_only_the_new_text_is_translated(console):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    before = {j["rec_id"] for j in console.ticket(rid)["journal"]}
    _send(console, _hans(console), f"AW: [Incident #{num}] Laptop", NEW_TEXT + QUOTED)
    j = _new_journal(console, rid, before)
    tr = _journal_translation(console, rid, j["rec_id"])
    assert tr["source_text"] == NEW_TEXT and tr["translated_text"] == "Thank you, the laptop starts again."
    rows = console.admin.get("/api/admin/translation-log", params={"rec": j["rec_id"][:12]}).json()["rows"]
    assert [r["char_count"] for r in rows if r["operation"] == "translate"] == [len(NEW_TEXT)]   # only new text sent


# ------------------------------------------------------------------ 6. Waiting for Customer -> Active
def test_waiting_for_customer_reopens_on_reply(console, stack):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    r = httpx.patch(f"{stack['mi']}/api/odata/businessobject/incidents('{rid}')", headers=ODATA_KEY,
                    json={"Status": "Waiting for Customer"}, timeout=WAIT)
    assert r.status_code in (200, 204), r.text
    _send(console, _hans(console), f"RE: [Incident #{num}] Laptop", NEW_TEXT)
    d = console.ticket(rid)
    assert d["ticket"]["status"] == "Active"
    assert any(j["kind"] == "note" and j["created_by"] == "System" and "Waiting for Customer" in j["body"] for j in d["journal"])


# ------------------------------------------------------------------ 7. service down
def test_service_down_email_still_attached_translation_failed(console):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    before = {j["rec_id"] for j in console.ticket(rid)["journal"]}
    console.set_down(True)
    try:
        _, res = _send(console, _hans(console), f"RE: [Incident #{num}] Laptop", NEW_TEXT)
        assert res["incident_rec_id"] == rid
        j = _new_journal(console, rid, before)
        tr = _journal_translation(console, rid, j["rec_id"], status=("failed",))
        assert tr["error_code"] == "WSC_UNREACHABLE"
    finally:
        console.set_down(False)
    # retry (Re-translate) once the service is back
    r = console.post(f"/api/actions/translate/incident/{rid}", json={"target_lang": "en", "force": True,
                     "fields": [{"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"}]}).json()
    assert r["status"] == "done"


# ------------------------------------------------------------------ Service Requests + outbound subject
def test_service_request_reply_attaches_to_the_service_request(console):
    sr = console.get("/api/ui/tickets/servicereq").json()[0]
    count0, j0 = _incident_count(console), len(console.ticket(sr["rec_id"], "servicereq")["journal"])
    _, res = _send(console, _hans(console), f"RE: [Service Request #{sr['number']}] Zugang", "Danke!")
    assert res["incident_rec_id"] == sr["rec_id"] and _incident_count(console) == count0
    assert len(console.ticket(sr["rec_id"], "servicereq")["journal"]) == j0 + 1


def test_outbound_subject_carries_ticket_reference_once(console):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    dr = console.get(f"/api/email/draft/incident/{rid}").json()
    assert dr["subject"] == f"RE: [Incident #{num}] Laptop startet nicht nach Windows-Update"
    before = {j["rec_id"] for j in console.ticket(rid)["journal"]}
    _send(console, _hans(console), dr["subject"], NEW_TEXT)                  # customer answers with the same subject
    j = _new_journal(console, rid, before)
    again = console.get(f"/api/email/draft/incident/{rid}", params={"mode": "reply", "journal": j["rec_id"]}).json()
    assert again["subject"] == dr["subject"]                                 # no "RE: RE:" and one reference only
    sr = console.get("/api/ui/tickets/servicereq").json()[0]
    assert console.get(f"/api/email/draft/servicereq/{sr['rec_id']}").json()["subject"].startswith(
        f"RE: [Service Request #{sr['number']}] ")
