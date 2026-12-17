"""Tickets created by an agent from the console form ("+ New Incident" / "+ New Service Request").

Source = Phone (no email was received): no Journal.Email, and translation runs through the same
on-create trigger and inbound flow as emailed tickets (workflow.translate_sources)."""
import pytest

DE_SUBJECT = "Neuer Laptop für neue Kollegin"
DE_BODY = ("Hallo,\n\nich benötige einen neuen Laptop für eine neue Kollegin.\n"
           "Sie beginnt am 4. Januar in der Buchhaltung.")
DE_EDITED = ("Hallo,\n\nich benötige zwei neue Laptops für zwei neue Kolleginnen.\n"
             "Sie beginnen am 11. Januar in der Buchhaltung.")
EN_SUBJECT = "Printer on floor 3 is offline"
EN_BODY = "Hi,\n\nthe printer on floor 3 is not printing since this morning. Please check it.\n\nThanks"


def _customers(console) -> list[dict]:
    r = console.get("/api/ui/ticket-form/incident")
    assert r.status_code == 200, r.text
    return r.json()["customers"]


def _customer(console, name: str) -> dict:
    return next(p for p in _customers(console) if p["display_name"] == name)


def _create(console, obj: str, **body):
    return console.post(f"/api/ui/tickets/{obj}", json=body)


def _settled(trs):
    return len(trs) >= 2 and all(t["status"] != "pending" for t in trs)


def _cur(d, field, lang="en"):
    return [t for t in d["translations"] if t["source_field"] == field and t["target_lang"] == lang and not t["superseded"]]


def _count(console, obj):
    return len(console.get(f"/api/ui/tickets/{obj}").json())


# ---------------------------------------------------------------- created and translated
def test_german_incident_is_created_and_translated(console):
    hans = _customer(console, "Hans Müller")
    r = _create(console, "incident", customer_rec_id=hans["rec_id"], subject="Laptop startet nicht nach Windows-Update",
                symptom="Hallo Service Desk,\n\nseit dem Windows-Update heute Morgen startet mein Laptop nicht mehr.")
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["obj"] == "incident" and res["number"] and res["trace_id"]
    d = console.wait_translations(res["rec_id"], _settled)
    t = d["ticket"]
    assert t["source"] == "Phone" and t["status"] == "Logged" and t["category"] == "Unclassified"
    assert (t["service"], t["priority"], t["owner_team"]) == ("IT Service Desk", "3", "Service Desk")   # config defaults
    assert (t["customer_name"], t["customer_email"], t["customer_category"]) == \
        ("Hans Müller", hans["email"], "Employee")
    assert d["journal"] == []                                           # no email was received
    assert _cur(d, "Subject")[0]["translated_text"] == "Laptop does not start after Windows update"
    assert "Since the Windows update this morning" in _cur(d, "Symptom")[0]["translated_text"]
    assert all(x["direction"] == "inbound" and x["requested_by"] == "System" for x in d["translations"])
    assert d["translation_summary"] == {"status": "done", "badge": "DE→EN", "count": 2}


def test_german_service_request_is_created_and_translated(console):
    anna = _customer(console, "Anna Schmidt")
    n_inc = _count(console, "incident")
    r = _create(console, "servicereq", customer_rec_id=anna["rec_id"], subject=DE_SUBJECT, symptom=DE_BODY,
                priority="High", service="Hardware Request", owner_team="Workplace Support")
    assert r.status_code == 200, r.text
    rid = r.json()["rec_id"]
    d = console.wait_translations(rid, _settled, "servicereq")
    t = d["ticket"]
    assert t["source"] == "Phone" and t["status"] == "Submitted"
    assert (t["service"], t["priority"], t["owner_team"]) == ("Hardware Request", "High", "Workplace Support")
    assert _cur(d, "Subject")[0]["translated_text"] == "New laptop for new colleague"
    assert d["translation_summary"]["badge"] == "DE→EN" and d["translation_summary"]["status"] == "done"
    assert d["journal"] == []
    assert _count(console, "incident") == n_inc


def test_contact_can_be_the_customer(console):
    lars = _customer(console, "Lars Andersson")
    assert lars["type"] == "Contact"
    r = _create(console, "incident", customer_rec_id=lars["rec_id"], subject=EN_SUBJECT, symptom=EN_BODY)
    assert r.status_code == 200, r.text
    t = console.ticket(r.json()["rec_id"])["ticket"]
    assert (t["customer_name"], t["customer_category"]) == ("Lars Andersson", "Contact")


def test_english_text_is_skipped(console):
    emma = _customer(console, "Emma Johnson")
    rid = _create(console, "incident", customer_rec_id=emma["rec_id"], subject=EN_SUBJECT, symptom=EN_BODY).json()["rec_id"]
    d = console.wait_translations(rid, _settled)
    assert {x["status"] for x in d["translations"]} == {"skipped"}
    assert d["translation_summary"]["status"] == "skipped" and d["translation_summary"]["badge"] == "EN"


def test_service_down_ticket_created_translation_failed(console):
    hans = _customer(console, "Hans Müller")
    console.set_down(True)
    r = _create(console, "servicereq", customer_rec_id=hans["rec_id"], subject=DE_SUBJECT, symptom=DE_BODY)
    assert r.status_code == 200, r.text                                  # saving never depends on the service
    rid = r.json()["rec_id"]
    d = console.wait_translations(rid, _settled, "servicereq")
    assert {x["status"] for x in d["translations"]} == {"failed"}
    assert all(x["error_code"] for x in d["translations"])
    assert d["ticket"]["subject"] == DE_SUBJECT and d["ticket"]["symptom"] == DE_BODY   # ticket untouched
    assert d["translation_summary"]["status"] == "failed"


# ---------------------------------------------------------------- validation and permissions
HANS = "<hans>"      # replaced by Hans Müller's RecId


@pytest.mark.parametrize("body, status, text", [
    ({"subject": "Drucker", "symptom": "Geht nicht"}, 400, "Customer is required"),
    ({}, 400, "Customer is required"),
    ({"customer_rec_id": HANS, "subject": "", "symptom": "Geht nicht"}, 400, "Summary is required"),
    ({"customer_rec_id": HANS, "subject": "  ", "symptom": "Geht nicht"}, 400, "Summary is required"),
    ({"customer_rec_id": HANS, "subject": "Drucker"}, 400, "Description is required"),
    ({"customer_rec_id": HANS, "subject": "Drucker", "symptom": "   \n "}, 400, "Description is required"),
    ({"customer_rec_id": "does-not-exist", "subject": "Drucker", "symptom": "Geht nicht"}, 404, "Customer not found"),
])
def test_invalid_input_is_rejected(console, body, status, text):
    if body.get("customer_rec_id") == HANS:
        body = {**body, "customer_rec_id": _customer(console, "Hans Müller")["rec_id"]}
    n = _count(console, "incident")
    r = _create(console, "incident", **body)
    assert r.status_code == status, r.text
    assert text in r.json()["detail"]
    assert _count(console, "incident") == n


def test_only_incident_and_service_request(console):
    hans = _customer(console, "Hans Müller")
    for obj in ("journal_email", "translation", "employee"):
        assert _create(console, obj, customer_rec_id=hans["rec_id"], subject="x", symptom="y").status_code == 404


def test_wrong_role_gets_403(console):
    hans = _customer(console, "Hans Müller")
    try:
        for user in ("Alex Admin", "Anna Schmidt"):                     # Admin only / Self-Service
            u = console.login(user)
            assert "create_ticket" not in u["permissions"]
            n = _count(console, "incident")
            r = _create(console, "incident", customer_rec_id=hans["rec_id"], subject="Drucker", symptom="Geht nicht")
            assert r.status_code == 403, r.text
            assert console.get("/api/ui/ticket-form/incident").status_code == 403
            assert _count(console, "incident") == n
    finally:
        console.login("Service Desk")
    assert "create_ticket" in console.get("/api/ui/meta").json()["user"]["permissions"]
    for name in ("Anna Keller", "Marco Bianchi"):                        # Service Desk Analyst only
        assert "create_ticket" in next(u for u in console.users() if u["name"] == name)["permissions"]


def test_form_defaults_and_customers(console):
    inc = console.get("/api/ui/ticket-form/incident").json()
    sr = console.get("/api/ui/ticket-form/servicereq").json()
    assert inc["defaults"] == {"service": "IT Service Desk", "priority": "3", "owner_team": "Service Desk"}
    assert sr["defaults"] == {"service": "General Request", "priority": "Medium", "owner_team": "Service Desk"}
    assert inc["source"] == sr["source"] == "Phone"
    assert "Workplace Devices" in inc["suggestions"]["service"] and "Hardware Request" in sr["suggestions"]["service"]
    types = {p["display_name"]: p["type"] for p in inc["customers"]}
    assert types["Hans Müller"] == "Employee" and types["João Silva"] == "Contact"
    assert all(p["rec_id"] for p in inc["customers"])
    assert console.get("/api/ui/ticket-form/journal_email").status_code == 404


# ---------------------------------------------------------------- edit afterwards
def test_edit_of_manual_ticket_retranslates_only_changed_field(console):
    old = console.settings()
    console.put_settings(auto_retranslate_on_update=True)
    try:
        hans = _customer(console, "Hans Müller")
        rid = _create(console, "servicereq", customer_rec_id=hans["rec_id"], subject=DE_SUBJECT, symptom=DE_BODY).json()["rec_id"]
        before = console.wait_translations(rid, _settled, "servicereq")
        r = console.c.patch(f"/api/ui/tickets/servicereq/{rid}", json={"symptom": DE_EDITED})
        assert r.status_code == 200, r.text
        assert r.json()["changed"] == r.json()["retranslate"] == ["Symptom"]
        d = console.wait_translations(rid, lambda t: len(t) == 3 and _settled(t), "servicereq")
        new, = _cur(d, "Symptom")
        assert "two new laptops for two new colleagues" in new["translated_text"]
        assert new["requested_by"] == "System (update)"
        assert [x["rec_id"] for x in _cur(d, "Subject")] == [x["rec_id"] for x in _cur(before, "Subject")]
        upd = [x for x in console.log_rows(rid) if x["flow"] == "on_update"]
        assert sorted(x["operation"] for x in upd) == ["detect", "translate"]
    finally:
        console.put_settings(auto_retranslate_on_update=old["auto_retranslate_on_update"])


# ---------------------------------------------------------------- email path unchanged
def test_email_still_creates_incident_and_service_request(console):
    samples = {s["id"]: s for s in console.samples()["samples"]}
    for sid, obj in (("de-laptop", "incident"), ("de-request", "servicereq")):
        s = samples[sid]
        tid = console.post("/api/ui/mailbox/send", json={"from_address": s["from"], "to_address": s["to"],
                                                         "subject": s["subject"], "body": s["body"]}).json()["trace_id"]
        res = console.wait_listener(tid)
        assert res["status"] == "processed" and res["created"] and res["ticket_obj"] == obj
        d = console.wait_translations(res["incident_rec_id"], _settled, obj)
        assert d["ticket"]["source"] == "Email"
        assert [j["kind"] for j in d["journal"]] == ["email"]
        assert d["translation_summary"]["badge"] == "DE→EN" and d["translation_summary"]["status"] == "done"
