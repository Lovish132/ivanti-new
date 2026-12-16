"""Email form (Flow C): Reply / Reply All / Forward / Add > Email.

Nothing is sent until Save (= Send), as in the ITSM email form.
  GET  /api/email/draft/{obj}/{rec_id}?mode=reply|reply_all|forward|new&journal=RecId
  POST /api/email/preview/{obj}/{rec_id}           translate the agent's text (sync or async job)
  GET  /api/email/preview/{obj}/{rec_id}/job/{id}  poll the async job
  POST /api/email/back-translate/{obj}/{rec_id}
  POST /api/email/send/{obj}/{rec_id}
  POST /api/email/cancel/{obj}/{rec_id}            "Translation unavailable" -> Cancel (logged)
  POST /api/email/retry/{obj}/{rec_id}/{journal}   resend a failed outgoing email (saved text, no new translation)
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..flows.outbound import OutboundError
from ..flows.registry import registry
from ..ivanti_client.base import IvantiError
from ..ivanti_client.factory import get_client
from ..session import require
from ..wsc.connection import WscError

router = APIRouter(prefix="/api/email", tags=["email form"])
TICKETS = ("incident", "servicereq")


def _flow():
    return registry.get("outbound")


async def _ticket(obj: str, rec_id: str) -> dict:
    if obj not in TICKETS:
        raise HTTPException(404, "Unknown ticket object")
    rec = await get_client().get(obj, rec_id)
    if not rec:
        raise HTTPException(404, "Record not found")
    return rec


def _wsc_error(exc: WscError) -> HTTPException:
    # 503 = "Translation unavailable" -> the form offers "Send original text / Cancel"
    return HTTPException(503, {"code": exc.code, "message": exc.message})


@router.get("/draft/{obj}/{rec_id}")
async def draft(obj: str, rec_id: str, request: Request,
                mode: Literal["reply", "reply_all", "forward", "new"] = "reply", journal: Optional[str] = None) -> dict:
    user = await require(request, "email")
    rec = await _ticket(obj, rec_id)
    return await _flow().draft(get_client(), obj, rec, user.agent, mode, journal)


class PreviewIn(BaseModel):
    text: str = Field(min_length=1)
    target_lang: str = Field(min_length=2, max_length=5)
    source_lang: Optional[str] = None
    force: bool = False                                   # "Re-translate": skip the preview cache
    log_object: Optional[Literal["journal_note"]] = None  # customer-visible note form: log as Journal.Notes


@router.post("/preview/{obj}/{rec_id}")
async def preview(obj: str, rec_id: str, body: PreviewIn, request: Request) -> dict:
    user = await require(request, "reply_with_translation")
    await _ticket(obj, rec_id)
    try:
        return await _flow().preview(get_client(), obj, rec_id, user.agent, body.text, body.target_lang.lower(),
                                     body.source_lang, force=body.force, log_object=body.log_object)
    except OutboundError as exc:
        raise HTTPException(exc.status, exc.message)
    except WscError as exc:
        raise _wsc_error(exc)


@router.get("/preview/{obj}/{rec_id}/job/{job_id}")
async def preview_job(obj: str, rec_id: str, job_id: str, request: Request) -> dict:
    user = await require(request, "reply_with_translation")
    try:
        return await _flow().preview_job(get_client(), obj, rec_id, user.agent, job_id)
    except WscError as exc:
        raise _wsc_error(exc)


class BackIn(BaseModel):
    text: str = Field(min_length=1)
    from_lang: str
    to_lang: str
    log_object: Optional[Literal["journal_note"]] = None


@router.post("/back-translate/{obj}/{rec_id}")
async def back_translate(obj: str, rec_id: str, body: BackIn, request: Request) -> dict:
    user = await require(request, "reply_with_translation")
    try:
        return await _flow().back_translate(get_client(), obj, rec_id, user.agent, body.text,
                                            body.from_lang.lower(), body.to_lang.lower(), log_object=body.log_object)
    except WscError as exc:
        raise _wsc_error(exc)


class SendIn(BaseModel):
    to: str
    cc: Optional[str] = None
    subject: str
    body: str                                  # the agent's original text
    translate: bool = False                    # "Translate before sending"
    translated_text: Optional[str] = None      # final (possibly edited) translation
    machine_text: Optional[str] = None         # engine output before edits
    target_lang: Optional[str] = None
    source_lang: Optional[str] = None
    engine: Optional[str] = None
    include_original: Optional[bool] = None
    include_original_position: Optional[Literal["above", "below"]] = None
    add_disclaimer: Optional[bool] = None
    send_original: bool = False                # chosen in the "Translation unavailable" dialog
    error_code: Optional[str] = None
    reply_to_journal: Optional[str] = None     # Journal.Email answered (sets In-Reply-To / References)


@router.post("/send/{obj}/{rec_id}")
async def send(obj: str, rec_id: str, body: SendIn, request: Request) -> dict:
    user = await require(request, "reply_with_translation" if body.translate else "email")
    rec = await _ticket(obj, rec_id)
    try:
        return await _flow().send(get_client(), obj, rec, user.agent, body.model_dump())
    except OutboundError as exc:
        raise HTTPException(exc.status, exc.message)
    except IvantiError as exc:
        raise HTTPException(502, exc.message)


class CancelIn(BaseModel):
    error_code: Optional[str] = None


@router.post("/cancel/{obj}/{rec_id}")
async def cancel(obj: str, rec_id: str, body: CancelIn, request: Request) -> dict:
    user = await require(request, "email")
    await _flow().log_cancel(obj, rec_id, user.agent, body.error_code)
    return {"status": "cancelled"}


@router.post("/retry/{obj}/{rec_id}/{journal_rec_id}")
async def retry_send(obj: str, rec_id: str, journal_rec_id: str, request: Request) -> dict:
    user = await require(request, "email")
    rec = await _ticket(obj, rec_id)
    try:
        return await _flow().retry_send(get_client(), obj, rec, user.agent, journal_rec_id)
    except OutboundError as exc:
        raise HTTPException(exc.status, exc.message)
