"""Baseline (written before the journal-record / emails-in-dialog / detect-once changes):
current behaviour that must not change."""
from .conftest import WAIT  # noqa: F401


def _follow_up(console, rid):
    num = console.ticket(rid)["ticket"]["number"]
    s = console.samples()["samples"][0]
    res = console.wait_listener(console.send_mail(s["from"], f"RE: Laptop [Incident #{num}]",
                                                  "Vielen Dank, der Laptop startet wieder."))
    d = console.wait_translations(rid, lambda trs: any(t["parent_object"] == "Journal.Email" and t["status"] == "done"
                                                       for t in trs))
    return res, d


def test_baseline_followup_email_translated_once(console):
    rid = console.new_de_incident()
    res, d = _follow_up(console, rid)
    assert res["incident_rec_id"] == rid
    jt = [t for t in d["translations"] if t["parent_object"] == "Journal.Email"]
    assert len(jt) == 1 and jt[0]["direction"] == "inbound" and jt[0]["source_lang"] == "de"
    assert jt[0]["translated_text"] == "Thank you, the laptop starts again."
    assert sum(1 for j in d["journal"] if j["kind"] == "email") == 2       # initial + follow-up


def test_baseline_translate_journal_email_from_dialog(console):
    """Dialog with one journal email selected: own DT_Translation, no new journal entry."""
    rid = console.new_de_incident()
    _, d = _follow_up(console, rid)
    before = len(d["journal"])
    j = next(x for x in d["journal"] if x["subject"].startswith("RE: Laptop"))
    console.login("Marco")
    r = console.post(f"/api/actions/translate/incident/{rid}", json={
        "target_lang": "it", "fields": [{"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"}]}).json()
    assert r["status"] == "done"
    d2 = console.ticket(rid)
    assert len(d2["journal"]) == before
    tr = [t for t in d2["translations"] if t["parent_rec_id"] == j["rec_id"] and t["target_lang"] == "it"]
    assert len(tr) == 1 and tr[0]["direction"] == "on_demand" and tr[0]["source_field"] == "EmailBody"
    assert tr[0]["translated_text"] == "Grazie, il portatile si avvia di nuovo."
    # cache: same request again -> reused
    assert console.post(f"/api/actions/translate/incident/{rid}", json={
        "target_lang": "it", "fields": [{"obj": "journal_email", "rec_id": j["rec_id"], "field": "EmailBody"}]}).json()["reused"] == 1
