"""Public API: /v1/detect, /v1/translate, /v1/translate/async, /v1/jobs/{id},
/v1/languages, /health."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..config import get_settings
from ..errors import ERROR_CATALOG, ErrorCode, ServiceError
from ..models import (
    DetectRequest, DetectResponse, ErrorResponse, HealthResponse, JobAccepted, JobResponse,
    LanguagesResponse, TranslateRequest, TranslateResponse,
)
from ..security import require_api_key


def _err(*codes: ErrorCode) -> dict:
    out: dict = {}
    for c in codes:
        status = ERROR_CATALOG[c][0]
        desc = out.get(status, {}).get("description")
        out[status] = {"model": ErrorResponse,
                       "description": (desc + " | " if desc else "") + f"{c.value}: {ERROR_CATALOG[c][2]}"}
    return out


AUTH_ERRORS = (ErrorCode.AUTH_MISSING_KEY, ErrorCode.AUTH_INVALID_KEY, ErrorCode.VALIDATION_ERROR)
ENGINE_ERRORS = (ErrorCode.ENGINE_NOT_CONFIGURED, ErrorCode.ENGINE_AUTH_FAILED, ErrorCode.ENGINE_UNAVAILABLE,
                 ErrorCode.ENGINE_TIMEOUT, ErrorCode.ENGINE_ERROR, ErrorCode.REQUEST_TIMEOUT)

v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_api_key)])
public = APIRouter()


def _rid(request: Request, body_request_id: str | None = None) -> str:
    """X-Request-ID header wins; else the body's request_id; else a generated id."""
    if body_request_id and not request.headers.get("X-Request-ID"):
        request.state.request_id = body_request_id
    return request.state.request_id


async def _with_request_timeout(coro):
    limit = get_settings().engine.request_timeout_seconds
    try:
        return await asyncio.wait_for(coro, timeout=limit)
    except asyncio.TimeoutError:
        raise ServiceError(ErrorCode.REQUEST_TIMEOUT, f"Request exceeded {limit:g}s")


@v1.post("/detect", response_model=DetectResponse, tags=["translation"],
         summary="Detect the language of a text",
         responses=_err(*AUTH_ERRORS, ErrorCode.DETECTION_FAILED, *ENGINE_ERRORS))
async def detect(body: DetectRequest, request: Request) -> DetectResponse:
    if len(body.text) > get_settings().limits.sync_max_chars:
        body = DetectRequest(text=body.text[: get_settings().limits.sync_max_chars], client_ref=body.client_ref)
    return await _with_request_timeout(
        request.app.state.pipeline.detect(body.text, _rid(request), body.client_ref))


@v1.post("/translate", response_model=TranslateResponse, tags=["translation"],
         summary="Translate text synchronously (up to limits.sync_max_chars)",
         responses=_err(*AUTH_ERRORS, ErrorCode.UNSUPPORTED_LANGUAGE, ErrorCode.TEXT_TOO_LONG,
                        ErrorCode.DETECTION_FAILED, *ENGINE_ERRORS))
async def translate(body: TranslateRequest, request: Request) -> TranslateResponse:
    limit = get_settings().limits.sync_max_chars
    if len(body.text) > limit:
        raise ServiceError(ErrorCode.TEXT_TOO_LONG,
                           f"Text has {len(body.text)} chars; sync limit is {limit}. Use POST /v1/translate/async.")
    return await _with_request_timeout(request.app.state.pipeline.translate(body, _rid(request, body.request_id)))


@v1.post("/translate/async", response_model=JobAccepted, status_code=202, tags=["translation"],
         summary="Queue a long translation; poll GET /v1/jobs/{job_id}",
         responses=_err(*AUTH_ERRORS, ErrorCode.UNSUPPORTED_LANGUAGE, ErrorCode.TEXT_TOO_LONG))
async def translate_async(body: TranslateRequest, request: Request) -> JSONResponse:
    s = get_settings()
    if len(body.text) > s.limits.async_max_chars:
        raise ServiceError(ErrorCode.TEXT_TOO_LONG,
                           f"Text has {len(body.text)} chars; async limit is {s.limits.async_max_chars}.")
    if body.target_lang.lower() not in s.languages:
        raise ServiceError(ErrorCode.UNSUPPORTED_LANGUAGE, f"Target language '{body.target_lang}' is not enabled")
    job_id = request.app.state.jobs.submit(body, _rid(request, body.request_id))
    payload = JobAccepted(job_id=job_id, status="queued", poll_url=f"/v1/jobs/{job_id}")
    return JSONResponse(status_code=202, content=payload.model_dump())


@v1.get("/jobs/{job_id}", response_model=JobResponse, tags=["translation"],
        summary="Get async job status/result",
        responses=_err(*AUTH_ERRORS, ErrorCode.JOB_NOT_FOUND))
async def get_job(job_id: str, request: Request) -> JobResponse:
    return request.app.state.jobs.get(job_id)


@v1.get("/languages", response_model=LanguagesResponse, tags=["translation"], summary="Enabled languages")
async def languages(request: Request) -> LanguagesResponse:
    engine = request.app.state.engine
    return LanguagesResponse(engine=engine.name, languages=engine.supported_languages())


@public.get("/health", response_model=HealthResponse, tags=["ops"], summary="Liveness + engine configuration")
async def health(request: Request) -> HealthResponse:
    s = get_settings()
    engine = request.app.state.engine
    configured = engine.is_configured()
    return HealthResponse(status="ok" if configured else "degraded", service=s.service.name,
                          version=s.service.version, engine=engine.name, engine_configured=configured,
                          languages=s.languages)
