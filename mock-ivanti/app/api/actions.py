"""Toolbar quick actions.

  POST /api/actions/translate/{obj}/{rec_id}              Flow B "Translate" (Web Request quick action)
  POST /api/actions/reply-with-translation/{obj}/{rec_id}  Flow C - opens the email form with translation on

Both check the role (Service Desk Analyst) and TranslationSettings. Flow B runs
synchronously for short text (like a Web Request quick action) and in the
background above the async threshold (the Translations tab shows "Translating...").
"""
from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..flows.base import FlowContext, load_translation_settings
from ..flows.registry import registry
from ..ivanti_client.base import IvantiError
from ..ivanti_client.factory import get_client
from ..mapping import get_mapping
from ..trace import current_trace
from ..session import require

router = APIRouter(prefix="/api/actions", tags=["quick actions"])
TICKETS = ("incident", "servicereq")
_bg: set[asyncio.Task] = set()


class FieldSel(BaseModel):
    obj: str
    rec_id: str
    field: str


class TranslateIn(BaseModel):
    target_lang: str = Field(min_length=2, max_length=5)
    fields: list[FieldSel] = Field(min_length=1)
    force: bool = False   # "Re-translate"


async def _ticket(obj: str, rec_id: str) -> dict:
    if obj not in TICKETS:
        raise HTTPException(404, f"Quick actions exist on {', '.join(TICKETS)} only")
    try:
        rec = await get_client().get(obj, rec_id)
    except IvantiError as exc:
        raise HTTPException(502, exc.message)
    if not rec:
        raise HTTPException(404, "Record not found")
    return rec


@router.post("/translate/{obj}/{rec_id}")
async def translate(obj: str, rec_id: str, body: TranslateIn, request: Request) -> dict:
    user = await require(request, "translate")
    rec = await _ticket(obj, rec_id)
    s = await load_translation_settings()
    trace = str(uuid.uuid4())
    current_trace.set(trace)
    ctx = FlowContext(obj=obj, record=rec, trace_id=trace, requested_by=user.name,
                      payload={"target_lang": body.target_lang.lower(), "agent_lang": user.lang, "force": body.force,
                               "fields": [f.model_dump() for f in body.fields]})
    flow = registry.get("on_demand")
    # Long text -> background (async job + polling); the form shows "Translating..."
    client = get_client()
    long_text = False
    for f in body.fields:
        r = rec if f.rec_id == rec_id else await client.get(f.obj, f.rec_id)
        logical = get_mapping().obj(f.obj).logical_of(f.field) if f.obj in get_mapping().objects else None
        if r and logical and len(str(r.get(logical) or "")) > s.async_threshold_chars:
            long_text = True
    if long_text:
        task = asyncio.create_task(flow.execute(ctx))
        _bg.add(task)
        task.add_done_callback(_bg.discard)
        return {"status": "pending", "message": "Long text - translating in the background", "trace_id": trace}
    res = await flow.execute(ctx)
    return {"status": res.status, "message": res.message, "reused": res.reused, "error_code": res.error_code,
            "trace_id": trace, "records": [r.get("rec_id") for r in res.records]}


@router.post("/reply-with-translation/{obj}/{rec_id}")
async def reply_with_translation(obj: str, rec_id: str, request: Request, journal: str | None = None) -> dict:
    """Opens the email form (reply to the latest incoming email) with 'Translate before sending' on."""
    user = await require(request, "reply_with_translation")
    rec = await _ticket(obj, rec_id)
    client = get_client()
    if not journal:
        incoming = [j for j in await client.query("journal_email", {"parent_rec_id": rec_id}, orderby="created_on desc")
                    if (j.get("direction") or "").lower() == "incoming"]
        journal = incoming[0]["rec_id"] if incoming else None
    draft = await registry.get("outbound").draft(client, obj, rec, user.agent, "reply" if journal else "new", journal)
    draft["translate_default"] = draft["outbound_disabled_reason"] is None
    return draft
