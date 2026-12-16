"""DT_TranslationLog writer: one row per call to the translation service.

Metadata only (flow, object, record id, languages, sizes, engine, status,
latency, user) - never the text. Written through the IvantiClient, so in real
mode it lands in the tenant (if the client created the optional object).
Logging must never break a translation: failures are reported in the
processing log and swallowed.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .config import get_settings
from .ivanti_client.base import IvantiError
from .ivanti_client.factory import get_client
from .runtime import get_runtime

if TYPE_CHECKING:
    from .wsc.connection import CallContext


async def log_call(ctx: "CallContext", operation: str, *, status: str, error_code: str | None = None,
                   char_count: int | None = None, source_lang: str | None = None, target_lang: str | None = None,
                   engine: str | None = None, latency_ms: int | None = None) -> None:
    if not get_settings().translation_log.enabled:
        return
    try:
        await get_client().create("translation_log", {
            "flow": ctx.flow, "operation": operation, "parent_object": ctx.parent_object,
            "parent_rec_id": ctx.parent_rec_id, "source_lang": source_lang, "target_lang": target_lang,
            "char_count": char_count, "engine": engine, "status": status, "error_code": error_code,
            "latency_ms": latency_ms, "requested_by": ctx.requested_by or "System",
            "environment": get_runtime().active_env,
        })
    except IvantiError as exc:
        from .processing_log import plog
        plog("translation", f"Translation log not written ({exc.message})", "warn")
