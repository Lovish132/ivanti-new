"""Translation Service - FastAPI application entry point."""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import engine_settings
from .api.admin import router as admin_router
from .api.routes import public, v1
from .config import get_settings
from .engines.factory import create_engine
from .errors import ErrorCode, ServiceError
from .jobs.store import JobStore
from .logging_setup import log_event, setup_logging
from .pipeline.pipeline import TranslationPipeline

settings = get_settings()
setup_logging(settings.service.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    source = engine_settings.init(settings)  # .env values, then saved admin changes
    engine = create_engine(settings)
    app.state.engine = engine
    app.state.pipeline = TranslationPipeline(settings, engine)
    app.state.jobs = JobStore(settings, app.state.pipeline)
    log_event("startup", engine=engine.name, source=source, status="configured" if engine.is_configured() else "not_configured")
    yield
    await app.state.engine.aclose()


app = FastAPI(
    title="Translation Service",
    version=settings.service.version,
    description=(
        "Language detection and translation for ITSM tickets. Pipeline: detect -> mask PII -> "
        "translate -> unmask. Authenticate with the `X-API-Key` header. Text is never logged."
    ),
    lifespan=lifespan,
)
app.include_router(v1)
app.include_router(public)
app.include_router(admin_router)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    t0 = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    log_event("http", request_id=request.state.request_id, method=request.method, path=request.url.path,
              http_status=response.status_code, latency_ms=int((time.perf_counter() - t0) * 1000),
              key_id=getattr(request.state, "key_id", None))
    return response


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError):
    log_event("error", request_id=_rid(request), error_code=exc.code.value, http_status=exc.status)
    return JSONResponse(status_code=exc.status, content=exc.to_dict(_rid(request)))


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    # Never echo the input back (it may contain the text).
    fields = ", ".join(".".join(str(p) for p in e["loc"] if p != "body") + f": {e['msg']}" for e in exc.errors())
    err = ServiceError(ErrorCode.VALIDATION_ERROR, f"Invalid request - {fields}")
    return JSONResponse(status_code=err.status, content=err.to_dict(_rid(request)))


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    log_event("error", request_id=_rid(request), error_code=ErrorCode.INTERNAL_ERROR.value)
    err = ServiceError(ErrorCode.INTERNAL_ERROR)
    return JSONResponse(status_code=err.status, content=err.to_dict(_rid(request)))
