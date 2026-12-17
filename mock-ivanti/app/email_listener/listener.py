"""Email Listener simulation - the same steps Ivanti's Email Listener performs:

  1. email received on the service desk mailbox
  2. match the sender address to an Employee, else a Contact
  3. threading (email_listener/threading.py): In-Reply-To/References -> a stored Message-ID, or a
     ticket reference in the subject ("[Incident #12345]", "Incident 12345", "[Service Request #...]")
     -> add to that ticket (Summary/Description never change), else create a new ticket:
     a Service Request when sent to email_listener.service_request_address, otherwise an Incident
  4. create Journal.Email (Direction=Incoming) linked via ParentLink
  5. on-create triggers queue the translation workflow (runs in background)

All writes go through the IvantiClient, so this works the same in mock and real mode.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

from ..config import get_settings
from ..ivanti_client.base import IvantiError
from ..ivanti_client.factory import get_client
from ..mapping import get_mapping
from ..processing_log import plog
from ..mail.smtp import new_message_id
from ..tenant.store import utcnow
from ..trace import current_trace
from ..translation_log import log_call
from ..wsc.connection import CallContext
from .threading import match_existing_ticket, ticket_label


@dataclass
class InboundEmail:
    from_address: str
    to_address: str
    subject: str
    body: str
    headers: dict = field(default_factory=dict)    # Message-ID, In-Reply-To, References (optional)


async def _pause() -> None:
    delay = get_settings().email_listener.step_delay_ms
    if delay:
        await asyncio.sleep(delay / 1000)


def new_ticket_object(to_address: str) -> str:
    """Which business object a NEW email creates - decided by the mailbox it was sent to."""
    sr = get_settings().email_listener.service_request_address.strip().lower()
    recipients = re.findall(r"[^\s<>,;]+@[^\s<>,;]+", (to_address or "").lower())
    return "servicereq" if sr and sr in recipients else "incident"


async def _after_reply(client, obj: str, record: dict) -> None:
    """A customer reply: re-open the ticket if it was waiting for them (configurable, logged as a
    system note) and bump its Modified time. Summary/Description are never changed."""
    cfg = get_settings().email_listener.reopen_on_reply
    m = get_mapping()
    status = record.get("status") or ""
    if cfg.enabled and status in cfg.from_statuses and cfg.to_status != status:
        await client.update(obj, record["rec_id"], {"status": cfg.to_status})
        await client.create("journal_note", {
            "category": "Notes", "subject": "Status changed",
            "body": f"Status changed from '{status}' to '{cfg.to_status}' - the customer replied by email.",
            "parent_rec_id": record["rec_id"], "parent_category": m.obj(obj).display_name,
            "created_by": "System", "customer_visible": False,
        })
        plog("listener", f"Status '{status}' → '{cfg.to_status}' (customer replied) - system note added", "ok",
             ref=record["rec_id"])
    else:
        await client.update(obj, record["rec_id"], {"modified_on": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})


async def process_email(msg: InboundEmail, trace_id: str) -> dict:
    current_trace.set(trace_id)
    cfg = get_settings().email_listener
    client = get_client()
    m = get_mapping()
    result: dict = {"trace_id": trace_id}
    try:
        plog("listener", f"Email received from {msg.from_address} to {msg.to_address} "
                         f"(subject {len(msg.subject)} chars, body {len(msg.body)} chars)", "info")
        await _pause()

        # 2. sender -> Employee / Contact
        person, person_key = None, None
        for key in ("employee", "contact"):
            person = await client.find_one(key, {"email": msg.from_address.strip()})
            if person:
                person_key = key
                break
        if not person:
            plog("listener", f"No Employee or Contact matches {msg.from_address} - email rejected "
                             f"(unknown_sender_action={cfg.unknown_sender_action})", "error")
            result["status"] = "rejected"
            return result
        person_display = m.obj(person_key).display_name
        plog("listener", f"Sender matched to {person_display} '{person.get('display_name')}' "
                         f"(PreferredLanguage={person.get('preferred_language') or 'not set'})", "ok")
        await _pause()

        # 3. threading: does the email belong to an existing ticket? (headers first, then subject)
        incident, ticket_obj = None, new_ticket_object(msg.to_address)
        match = await match_existing_ticket(client, msg.subject, msg.headers)
        if match:
            incident, ticket_obj = match.record, match.obj
            label = ticket_label(ticket_obj)
            plog("listener", f"Threading: matched via {match.how} ({match.detail}) → {label} #{incident.get('number')} - "
                             "email will be added to its journal; Summary/Description stay unchanged", "ok",
                 ref=incident["rec_id"])
            await log_call(CallContext(flow="inbound", parent_object=m.obj(ticket_obj).display_name,
                                       parent_rec_id=incident["rec_id"], requested_by="Email Listener"),
                           "thread_match", status="ok")
            result["matched_via"] = match.how
        elif (hit := re.search(r"(Incident|Service Request|SR)\s*#?\s*(\d+)", msg.subject, re.I)):
            plog("listener", f"Subject references {hit.group(0)} but no such record exists - creating a new {ticket_label(ticket_obj)}", "warn")
        if not incident:
            d = cfg.new_service_request_defaults if ticket_obj == "servicereq" else cfg.new_incident_defaults
            label = ticket_label(ticket_obj)
            data = {
                **d, "subject": msg.subject, "symptom": msg.body,
                "customer_rec_id": person["rec_id"], "customer_category": person_display,
                "customer_name": person.get("display_name"), "customer_email": msg.from_address,
            }
            incident = await client.create(ticket_obj, {k: v for k, v in data.items() if k in m.obj(ticket_obj).fields})
            plog("listener", f"New {label} #{incident.get('number')} created (Status={d['status']}, "
                             f"Source={d['source']}, Customer={person.get('display_name')})", "ok", ref=incident["rec_id"])
            plog("listener", f"Threading: no match → created {label} #{incident.get('number')}", "info",
                 ref=incident["rec_id"])
            await log_call(CallContext(flow="inbound", parent_object=m.obj(ticket_obj).display_name,
                                       parent_rec_id=incident["rec_id"], requested_by="Email Listener"),
                           "thread_new", status="ok")
            result["created"] = True
        await _pause()

        # 4. Journal.Email linked to the ticket (full raw body; only its new text is translated later)
        hdr = {k.lower(): v for k, v in (msg.headers or {}).items() if v}
        in_reply = " ".join(x for x in (hdr.get("in-reply-to"), hdr.get("references")) if x) or None
        journal = await client.create("journal_email", {
            "category": "Email", "subject": msg.subject, "body": msg.body,
            "from_address": msg.from_address, "to_address": msg.to_address, "direction": "Incoming",
            "parent_rec_id": incident["rec_id"], "parent_category": m.obj(ticket_obj).display_name,
            "created_by": "Email Listener", "message_id": hdr.get("message-id") or new_message_id(),
            "in_reply_to": in_reply[:1000] if in_reply else None,
        })
        plog("listener", f"Journal.Email linked to {ticket_label(ticket_obj)} #{incident.get('number')} via ParentLink", "ok",
             ref=journal.get("rec_id"))
        if match:
            await _after_reply(client, ticket_obj, incident)
        await _pause()

        # 5. triggers already queued by the tenant on create
        mode = client.mode
        plog("listener", "On-create workflow triggered: translation runs in the background "
                         f"({'mock tenant workflow engine' if mode == 'mock' else 'tenant workflow via REST create'}); "
                         "the agent never waits", "info")
        result.update(ticket_obj=ticket_obj, ticket_label=ticket_label(ticket_obj))
        result.update(status="processed", incident_number=incident.get("number"), incident_rec_id=incident["rec_id"])
        return result
    except IvantiError as exc:
        plog("listener", f"ITSM tenant call failed: {exc.message}", "error")
        result["status"] = "error"
        return result
