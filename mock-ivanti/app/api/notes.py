"""Add > Note (Journal.Notes) on Incidents and Service Requests.

  GET  /api/notes/draft/{obj}/{rec_id}   form defaults: target language + reason (same fallback
                                         order as Reply with translation) and which controls to show
  POST /api/notes/{obj}/{rec_id}         save the note. Internal notes are saved as written; customer-
                                         visible notes may be translated first (preview / edit /
                                         back-translate / disclaimer reuse the email-form endpoints
                                         with log_object=journal_note).
On-demand translation of an existing note is the normal "Translate" quick action (Flow B).
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..flows.base import FlowContext, load_translation_settings
from ..flows.outbound import OutboundError
from ..flows.registry import registry
from ..ivanti_client.base import IvantiError
from ..ivanti_client.factory import get_client
from ..session import require

router = APIRouter(prefix="/api/notes", tags=["notes"])
TICKETS = ("incident", "servicereq")


async def _ticket(obj: str, rec_id: str) -> dict:
    if obj not in TICKETS:
        raise HTTPException(404, "Unknown ticket object")
    rec = await get_client().get(obj, rec_id)
    if not rec:
        raise HTTPException(404, "Record not found")
    return rec


@router.get("/draft/{obj}/{rec_id}")
async def draft(obj: str, rec_id: str, request: Request) -> dict:
    user = await require(request, "email")
    rec = await _ticket(obj, rec_id)
    client = get_client()
    flow = registry.get("outbound")
    s = await load_translation_settings(client)
    target, reason, source_key = await flow.resolve_target(s, client, obj, rec)
    off = flow.disabled_reason(s, FlowContext(obj, rec))
    can_translate = user.can("reply_with_translation") and off is None and flow.notes_translation_enabled(s)
    return {
        "agent_lang": user.lang, "target_lang": target, "target_reason": reason, "target_source": source_key,
        "translation_available": can_translate,
        "translation_unavailable_reason": None if can_translate else (
            off or ("Journal.Notes is not enabled for translation" if not flow.notes_translation_enabled(s)
                    else "Your role cannot translate")),
        "settings": {
            "preview_required": s.preview_required, "allow_edit_translation": s.allow_edit_translation,
            "include_original": s.include_original, "include_original_position": s.include_original_position,
            "add_disclaimer": s.add_disclaimer, "async_threshold_chars": s.async_threshold_chars,
            "allowed_languages": s.allowed_languages, "disclaimer_texts": s.disclaimer_texts,
        },
    }


class NoteIn(BaseModel):
    body: str
    customer_visible: bool = False
    translate: bool = False                    # "Translate before saving" (customer-visible only)
    translated_text: Optional[str] = None
    machine_text: Optional[str] = None
    target_lang: Optional[str] = None
    source_lang: Optional[str] = None
    engine: Optional[str] = None
    include_original: Optional[bool] = None
    include_original_position: Optional[Literal["above", "below"]] = None
    add_disclaimer: Optional[bool] = None
    send_original: bool = False                # service down -> "Save note untranslated"
    error_code: Optional[str] = None


@router.post("/{obj}/{rec_id}")
async def save(obj: str, rec_id: str, body: NoteIn, request: Request) -> dict:
    user = await require(request, "reply_with_translation" if body.translate and body.customer_visible else "email")
    rec = await _ticket(obj, rec_id)
    try:
        return await registry.get("outbound").save_note(get_client(), obj, rec, user.agent, body.model_dump())
    except OutboundError as exc:
        raise HTTPException(exc.status, exc.message)
    except IvantiError as exc:
        raise HTTPException(502, exc.message)
