"""Regression: current behaviour of flows A, B and C on the console backend
(cache reuse, async jobs, PII masking, back-translate, fail-safe, Service Requests)."""
import email
import email.policy
import time

from .conftest import DE_LAPTOP_REPLY, WAIT


def _inbound(trs):
    return [t for t in trs if t["direction"] == "inbound"]


# ------------------------------------------------------------------ Flow A
def test_flow_a_inbound_translation_and_pii(console):
    rid = console.new_de_incident()
    d = console.ticket(rid)
    inb = {t["source_field"]: t for t in _inbound(d["translations"])}
    assert set(inb) == {"Subject", "Symptom"}
    assert inb["Subject"]["source_lang"] == "de" and inb["Subject"]["target_lang"] == "en"
    assert inb["Subject"]["translated_text"] == "Laptop does not start after Windows update"
    assert "+49 170 1234567" in inb["Symptom"]["translated_text"]          # PII restored
    assert d["translation_summary"]["badge"] == "DE→EN"
    # initial email is not translated twice
    journal_ids = {j["rec_id"] for j in d["journal"]}
    assert not [t for t in d["translations"] if t["parent_rec_id"] in journal_ids]


def test_flow_a_followup_threads_and_translates(console):
    rid = console.new_de_incident()
    num = console.ticket(rid)["ticket"]["number"]
    s = console.samples()["samples"][0]
    res = console.wait_listener(console.send_mail(s["from"], f"RE: Laptop [Incident #{num}]",
                                                  "Vielen Dank, der Laptop startet wieder."))
    assert res["incident_rec_id"] == rid and not res.get("created")
    d = console.wait_translations(rid, lambda trs: any(t["parent_object"] == "Journal.Email" and t["status"] == "done"
                                                       for t in trs))
    jt = [t for t in d["translations"] if t["parent_object"] == "Journal.Email"][0]
    assert jt["translated_text"] == "Thank you, the laptop starts again."


def test_flow_a_long_email_uses_async_job(console):
    long_s = next(s for s in console.samples()["samples"] if "async" in s["label"].lower())
    res = console.wait_listener(console.send_mail(long_s["from"], long_s["subject"], long_s["body"]))
    d = console.wait_translations(res["incident_rec_id"], lambda trs: any(t["source_field"] == "Symptom"
                                                                           and t["status"] == "done" for t in trs))
    sym = next(t for t in d["translations"] if t["source_field"] == "Symptom")
    assert sym["job_id"] and sym["char_count"] > 2000


def test_service_requests_list(console):
    rows = console.get("/api/ui/tickets/servicereq").json()
    assert isinstance(rows, list) and rows


# ------------------------------------------------------------------ Flow B
def _translate(console, rid, lang, fields=("Subject", "Symptom"), force=False):
    return console.post(f"/api/actions/translate/incident/{rid}", json={
        "target_lang": lang, "force": force,
        "fields": [{"obj": "incident", "rec_id": rid, "field": f} for f in fields]}).json()


def test_flow_b_on_demand_cache_and_retranslate(console):
    rid = console.new_de_incident()
    console.login("Marco")
    r1 = _translate(console, rid, "it")
    assert r1["status"] == "done" and r1["reused"] == 0
    d = console.ticket(rid)
    od = [t for t in d["translations"] if t["direction"] == "on_demand" and t["target_lang"] == "it"]
    assert {t["source_field"] for t in od} == {"Subject", "Symptom"}
    assert all(t["requested_by"] == "Marco Bianchi" for t in od)
    assert next(t for t in od if t["source_field"] == "Subject")["translated_text"].startswith("Il portatile")
    calls = len(console.log_rows(rid))
    r2 = _translate(console, rid, "it")                      # cache: no service call
    assert r2["reused"] == 2
    assert len(console.log_rows(rid)) == calls
    r3 = _translate(console, rid, "it", fields=("Subject",), force=True)   # Re-translate supersedes
    assert r3["status"] == "done" and r3["reused"] == 0
    subj = [t for t in console.ticket(rid)["translations"] if t["direction"] == "on_demand"
            and t["source_field"] == "Subject" and t["target_lang"] == "it"]
    assert sum(1 for t in subj if t["superseded"]) == 1 and sum(1 for t in subj if not t["superseded"]) == 1


# ------------------------------------------------------------------ Flow C
def test_flow_c_preview_back_translate_send(console, stack):
    rid = console.new_de_incident()
    d = console.ticket(rid)
    j = next(x for x in d["journal"] if x["kind"] == "email")
    dr = console.get(f"/api/email/draft/incident/{rid}", params={"mode": "reply", "journal": j["rec_id"]}).json()
    assert dr["target_lang"] == "de" and "customer profile" in dr["target_reason"]
    assert dr["subject"].startswith("RE: ") and f"[Incident #{d['ticket']['number']}]" in dr["subject"]
    pv = console.post(f"/api/email/preview/incident/{rid}", json={"text": DE_LAPTOP_REPLY, "target_lang": "de"}).json()
    assert pv["status"] == "done" and pv["source_lang"] == "en" and "Vielen Dank" in pv["translated_text"]
    bt = console.post(f"/api/email/back-translate/incident/{rid}",
                      json={"text": pv["translated_text"], "from_lang": "de", "to_lang": "en"}).json()
    assert bt["translated_text"].startswith("Hello Hans")
    edited = pv["translated_text"].replace("teilen Sie uns mit", "sagen Sie uns")
    before = len(list(stack["mail"].glob("*.eml")))
    sn = console.post(f"/api/email/send/incident/{rid}", json={
        "to": dr["to"], "subject": dr["subject"], "body": DE_LAPTOP_REPLY, "translate": True,
        "translated_text": edited, "machine_text": pv["translated_text"], "target_lang": "de",
        "source_lang": "en", "engine": pv["engine"]}).json()
    assert sn["send_status"] == "Sent" and sn["translated"] and sn["edited"]
    out = [t for t in console.ticket(rid)["translations"] if t["direction"] == "outbound"]
    assert out and out[0]["source_text"] == DE_LAPTOP_REPLY and out[0]["edited"] is True
    mails = sorted(stack["mail"].glob("*.eml"))
    assert len(mails) == before + 1
    body = email.message_from_bytes(mails[-1].read_bytes(), policy=email.policy.default).get_body(("plain",)).get_content()
    assert "sagen Sie uns" in body and "Diese Nachricht wurde automatisch" in body and "Original message (English)" in body


def test_flow_c_preview_required(console):
    rid = console.new_de_incident()
    r = console.post(f"/api/email/send/incident/{rid}", json={"to": "x@demo-company.example", "subject": "s",
                                                               "body": "Hello", "translate": True, "target_lang": "de"})
    assert r.status_code == 400


# ------------------------------------------------------------------ fail-safe
def test_service_down_b_and_c(console):
    rid = console.new_de_incident()
    console.set_down(True)
    try:
        b = _translate(console, rid, "fr", fields=("Subject",))
        assert b["status"] == "failed" and b["error_code"] == "WSC_UNREACHABLE"
        c = console.post(f"/api/email/preview/incident/{rid}", json={"text": "Kind regards", "target_lang": "de"})
        assert c.status_code == 503 and c.json()["detail"]["code"] == "WSC_UNREACHABLE"
    finally:
        console.set_down(False)
    # original ticket untouched
    assert console.ticket(rid)["ticket"]["subject"] == "Laptop startet nicht nach Windows-Update"
