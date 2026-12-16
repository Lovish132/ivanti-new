"""Backend for the agent console and requester mailbox pages.

Every read/write goes through the IvantiClient, so the console shows the same
data in mock mode and in real mode (against the mock or a real tenant)."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..config import get_settings
from ..email_listener.listener import InboundEmail, process_email
from ..flows.registry import registry
from ..ivanti_client.factory import get_client
from ..mapping import get_mapping
from ..processing_log import read as read_log
from ..runtime import get_runtime
from ..flows.base import load_translation_settings
from ..seed import load_seed
from ..session import COOKIE, current_user, switchable_users

router = APIRouter(prefix="/api/ui", tags=["console"])
TICKET_OBJECTS = ("incident", "servicereq")
_STATUS_RANK = {"pending": 4, "failed": 3, "done": 2, "skipped": 1}
_listener_results: dict[str, dict] = {}
_listener_tasks: set[asyncio.Task] = set()


def _ticket_badge(records: list[dict], ticket_rec_id: str | None) -> str | None:
    """The TICKET's language pair: detected language of its inbound Subject/Symptom -> the
    language it was translated to (the service desk language), e.g. "DE→EN"; just "EN" when no
    translation was needed. Outbound and on-demand translations never change it. Superseded
    inbound records still count (a Re-translate does not change the ticket's language)."""
    own = [r for r in records if ticket_rec_id and r.get("parent_rec_id") == ticket_rec_id
           and r.get("direction") == "inbound"]
    if not own:   # e.g. tickets whose only inbound translations are on journal emails
        own = [r for r in records if r.get("direction") == "inbound"]
    own.sort(key=lambda r: r.get("created_on") or "")
    for r in own:
        src, tgt = r.get("source_lang"), r.get("target_lang")
        if src and tgt and src != tgt:
            return f"{src.upper()}→{tgt.upper()}"
    for r in own:
        if r.get("source_lang"):
            return r["source_lang"].upper()
    if own and own[0].get("target_lang"):
        return f"?→{own[0]['target_lang'].upper()}"
    return None


def _summary(records: list[dict], ticket_rec_id: str | None = None) -> dict:
    """Status icon (unchanged rules) + the ticket's language badge (_ticket_badge)."""
    badge = _ticket_badge(records, ticket_rec_id)
    records = [r for r in records if not r.get("superseded")]
    inbound = [r for r in records if r.get("direction") == "inbound"]
    records = inbound or records
    if not records:
        return {"status": None, "badge": badge, "count": 0}
    status = max((r.get("status") or "" for r in records), key=lambda s: _STATUS_RANK.get(s, 0))
    return {"status": status, "badge": badge, "count": len(records)}


async def _translations_by_ticket(c, obj: str, tickets: list[dict]) -> dict[str, list[dict]]:
    ids = {t["rec_id"] for t in tickets}
    journal_parent: dict[str, str] = {}
    for jkey in ("journal_email", "journal_note"):
        for j in await c.query(jkey, select=["rec_id", "parent_rec_id"], top=500):
            if j.get("parent_rec_id") in ids:
                journal_parent[j["rec_id"]] = j["parent_rec_id"]
    out: dict[str, list[dict]] = {i: [] for i in ids}
    for tr in await c.query("translation", orderby="created_on desc", top=500):
        pid = tr.get("parent_rec_id")
        owner = pid if pid in ids else journal_parent.get(pid)
        if owner:
            out[owner].append(tr)
    return out


def _check_obj(obj: str) -> None:
    if obj not in TICKET_OBJECTS:
        raise HTTPException(404, f"Unknown ticket object '{obj}'")


@router.get("/meta")
async def meta(request: Request) -> dict:
    rt = get_runtime()
    s = get_settings()
    ts = await load_translation_settings()
    user = await current_user(request)
    return {
        "user": user.to_dict(),
        "users": [u.to_dict() for u in await switchable_users()],
        "translation": {"master_enabled": ts.master_enabled, "on_demand_enabled": ts.on_demand_enabled,
                        "outbound_enabled": ts.outbound_enabled, "service_desk_language": ts.service_desk_language,
                        "allowed_languages": ts.allowed_languages, "enabled_objects_fields": ts.enabled_objects_fields,
                        "cache_enabled": ts.cache_enabled},
        "mailpit_url": s.smtp.web_ui_url,
        "title": s.app.title,
        "active_env": rt.active_env,
        "environments": list(rt.envs),
        "ivanti_mode": rt.env.ivanti.mode,
        "ivanti_base_url": rt.env.ivanti.base_url,
        "wsc_name": rt.env.wsc.name,
        "simulate_service_down": rt.simulate_service_down,
        "service_desk_address": s.email_listener.service_desk_address,
        "languages": s.languages,
        "flows": [f.info() for f in registry.all()],
        "display_names": {k: o.display_name for k, o in get_mapping().objects.items()},
    }


@router.get("/tickets/{obj}")
async def list_tickets(obj: str) -> list[dict]:
    _check_obj(obj)
    c = get_client()
    tickets = await c.query(obj, orderby="created_on desc", top=200)
    trs = await _translations_by_ticket(c, obj, tickets)
    return [{**t, "translation": _summary(trs.get(t["rec_id"], []), t["rec_id"])} for t in tickets]


@router.get("/tickets/{obj}/{rec_id}")
async def ticket_detail(obj: str, rec_id: str) -> dict:
    _check_obj(obj)
    c = get_client()
    m = get_mapping()
    ticket = await c.get(obj, rec_id)
    if not ticket:
        raise HTTPException(404, "Record not found")

    customer = None
    cat = (ticket.get("customer_category") or "").lower()
    for key in ("employee", "contact"):
        if ticket.get("customer_rec_id") and (not cat or m.obj(key).display_name.lower() == cat):
            customer = await c.get(key, ticket["customer_rec_id"])
            if customer:
                customer["type"] = m.obj(key).display_name
                break

    parents: dict[str, tuple[str, dict]] = {rec_id: (obj, ticket)}
    journal = []
    for jkey in ("journal_email", "journal_note"):
        for j in await c.query(jkey, {"parent_rec_id": rec_id}):
            j["kind"] = "email" if jkey == "journal_email" else "note"
            j["object"] = m.obj(jkey).display_name
            journal.append(j)
            parents[j["rec_id"]] = (jkey, j)
    journal.sort(key=lambda j: j.get("created_on") or "", reverse=True)

    translations = []
    for tr in await c.query("translation", {"parent_rec_id": list(parents)}, orderby="created_on desc"):
        pkey, prec = parents[tr["parent_rec_id"]]
        logical = m.obj(pkey).logical_of(tr.get("source_field") or "")
        # a reply's translation covers only its new text (quoted history not translated)
        tr["original_text"] = tr.get("source_text") if tr.get("direction") != "outbound" and tr.get("source_text") \
            else (prec.get(logical) if logical else None)
        tr["parent_label"] = f"{m.obj(pkey).display_name}.{tr.get('source_field')}"
        translations.append(tr)

    return {"object": obj, "display_name": m.obj(obj).display_name, "ticket": ticket, "customer": customer,
            "journal": journal, "translations": translations, "translation_summary": _summary(translations, rec_id)}


@router.get("/journal/{kind}/{rec_id}")
async def journal_record(kind: str, rec_id: str) -> dict:
    """Journal.Email / Journal.Notes record view (opened from Activity History), with its parent
    ticket and all its DT_Translation records (superseded ones included)."""
    key = {"email": "journal_email", "note": "journal_note"}.get(kind)
    if not key:
        raise HTTPException(404, "Unknown journal kind")
    c = get_client()
    m = get_mapping()
    rec = await c.get(key, rec_id)
    if not rec:
        raise HTTPException(404, "Record not found")
    rec["kind"] = kind
    parent_om = m.by_display(rec.get("parent_category") or "")
    parent = await c.get(parent_om.key, rec["parent_rec_id"]) if parent_om else None
    translations = []
    for tr in await c.query("translation", {"parent_rec_id": rec_id}, orderby="created_on desc"):
        tr["original_text"] = tr.get("source_text") if tr.get("direction") != "outbound" and tr.get("source_text") \
            else rec.get("body")
        tr["parent_label"] = f"{m.obj(key).display_name}.{tr.get('source_field')}"
        translations.append(tr)
    return {"kind": kind, "object": key, "display_name": m.obj(key).display_name, "record": rec,
            "parent": {"obj": parent_om.key if parent_om else None, "display_name": parent_om.display_name if parent_om else None,
                       "rec_id": rec.get("parent_rec_id"), "number": (parent or {}).get("number"),
                       "subject": (parent or {}).get("subject")},
            "translations": translations}


@router.get("/people")
async def people() -> list[dict]:
    c = get_client()
    out = []
    for key in ("employee", "contact"):
        for p in await c.query(key, orderby="display_name", top=200):
            out.append({"type": get_mapping().obj(key).display_name, "display_name": p.get("display_name"),
                        "email": p.get("email"), "preferred_language": p.get("preferred_language")})
    return out


@router.get("/mailbox/samples")
async def samples() -> dict:
    seed = load_seed()
    emails = {p["key"]: p["email"] for p in seed.get("employees", []) + seed.get("contacts", [])}
    return {
        "service_desk_address": get_settings().email_listener.service_desk_address,
        "samples": [{"id": s["id"], "label": s["label"], "from": emails.get(s["from"], s["from"]),
                     "subject": s["subject"], "body": s["body"]} for s in seed.get("sample_emails", [])],
    }


class SendEmail(BaseModel):
    from_address: str = Field(min_length=3)
    to_address: str = Field(min_length=3)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    message_id: str | None = None      # optional mail headers (threading)
    in_reply_to: str | None = None
    references: str | None = None


@router.post("/mailbox/send")
async def send(mail: SendEmail) -> dict:
    trace_id = str(uuid.uuid4())

    async def _run() -> None:
        _listener_results[trace_id] = await process_email(
            InboundEmail(mail.from_address, mail.to_address, mail.subject, mail.body,
                         {"Message-ID": mail.message_id, "In-Reply-To": mail.in_reply_to,
                          "References": mail.references}), trace_id)

    task = asyncio.create_task(_run())
    _listener_tasks.add(task)
    task.add_done_callback(_listener_tasks.discard)
    return {"trace_id": trace_id}


@router.get("/trace/{trace_id}")
async def trace(trace_id: str, after: int = 0) -> dict:
    return {"entries": read_log(trace_id, after), "result": _listener_results.get(trace_id)}


class SessionIn(BaseModel):
    rec_id: str


@router.post("/session")
async def switch_user(body: SessionIn, response: Response) -> dict:
    """Demo 'Logged in as' switcher (not authentication)."""
    users = {u.rec_id: u for u in await switchable_users()}
    if body.rec_id not in users:
        raise HTTPException(404, "Unknown user")
    response.set_cookie(COOKIE, body.rec_id, httponly=True, samesite="lax")
    return users[body.rec_id].to_dict()


@router.get("/mailbox/inbox")
async def inbox(address: str) -> list[dict]:
    """Requester mailbox simulator: emails the service desk sent to this address."""
    addr = address.strip().lower()
    out = []
    for j in await get_client().query("journal_email", orderby="created_on desc", top=500):
        if (j.get("direction") or "").lower() != "outgoing":
            continue
        rcpts = [a.strip().lower() for a in ((j.get("to_address") or "") + "," + (j.get("cc_address") or "")).split(",")]
        if addr in rcpts:
            out.append({k: j.get(k) for k in ("rec_id", "subject", "body", "from_address", "to_address", "cc_address",
                                              "created_on", "send_status", "created_by", "message_id")})
    return out


@router.get("/log")
async def log(after: int = 0, limit: int = 200) -> list[dict]:
    return read_log(None, after, limit)
