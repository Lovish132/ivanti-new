"""Translation pipeline: detect -> mask PII -> chunk -> translate -> unmask.

Every engine call is bounded by engine.timeout_seconds. Only metadata is logged.
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, TypeVar

from ..config import Settings
from ..engines.base import DetectResult, TranslationEngine
from ..errors import ErrorCode, ServiceError
from ..logging_setup import log_event
from ..models import DetectResponse, TranslateRequest, TranslateResponse
from .chunker import chunk_text, join_chunks
from .pii import MaskResult, PiiMasker

T = TypeVar("T")


class TranslationPipeline:
    def __init__(self, settings: Settings, engine: TranslationEngine):
        self.s = settings
        self.engine = engine
        self.masker = PiiMasker(settings.pii.patterns)

    async def _bounded(self, coro: Awaitable[T], units: int = 1) -> T:
        """Bound an engine call: engine.timeout_seconds per chunk (units)."""
        limit = self.s.engine.timeout_seconds * max(1, units)
        try:
            return await asyncio.wait_for(coro, timeout=limit)
        except asyncio.TimeoutError:
            raise ServiceError(ErrorCode.ENGINE_TIMEOUT, f"{self.engine.name}: no answer within {limit:g}s")

    def _check_lang(self, lang: str, role: str) -> str:
        lang = lang.lower()
        if lang not in self.s.languages:
            raise ServiceError(ErrorCode.UNSUPPORTED_LANGUAGE,
                               f"{role} language '{lang}' is not enabled (enabled: {','.join(self.s.languages)})")
        return lang

    async def _detect_raw(self, text: str) -> DetectResult:
        # Mask before detection too: the engine never sees PII.
        masked = self.masker.mask(text).text if self.s.pii.enabled else text
        return await self._bounded(self.engine.detect(masked))

    async def detect(self, text: str, request_id: str, client_ref: str | None = None) -> DetectResponse:
        t0 = time.perf_counter()
        res = await self._detect_raw(text)
        log_event("detect", request_id=request_id, client_ref=client_ref, engine=self.engine.name,
                  source_lang=res.language, char_count=len(text),
                  latency_ms=int((time.perf_counter() - t0) * 1000), status="ok")
        return DetectResponse(request_id=request_id, language=res.language, confidence=res.confidence,
                              supported=res.language in self.s.languages, engine=self.engine.name)

    async def translate(self, req: TranslateRequest, request_id: str) -> TranslateResponse:
        t0 = time.perf_counter()
        target = self._check_lang(req.target_lang, "Target")
        detected = req.source_lang is None
        confidence = None
        if detected:
            res = await self._detect_raw(req.text)
            source, confidence = res.language, res.confidence
        else:
            source = req.source_lang  # type: ignore[assignment]
        source = self._check_lang(source, "Source")

        back = None
        if source == target:
            out = req.text
            skipped, masked_count, lost, n_chunks = True, 0, 0, 0
            back = req.text if req.back_translate else None
        else:
            use_mask = req.mask_pii and self.s.pii.enabled
            out, masked_count, lost, n_chunks = await self._translate_text(req.text, source, target, use_mask)
            skipped = False
            if req.back_translate:
                back, *_ = await self._translate_text(out, target, source, use_mask)

        latency = int((time.perf_counter() - t0) * 1000)
        log_event("translate", request_id=request_id, client_ref=req.client_ref, engine=self.engine.name,
                  direction=req.direction, back_translate=req.back_translate or None,
                  source_lang=source, target_lang=target, detected=detected, char_count=len(req.text),
                  chunks=n_chunks, pii_masked=masked_count, pii_lost=lost or None, latency_ms=latency,
                  status="skipped" if skipped else "ok")
        return TranslateResponse(
            request_id=request_id, source_lang=source, target_lang=target, detected=detected,
            confidence=confidence, translated_text=out, skipped=skipped, engine=self.engine.name,
            char_count=len(req.text), pii_masked=masked_count, latency_ms=latency,
            direction=req.direction, back_translated_text=back,
        )

    async def _translate_text(self, text: str, source: str, target: str, use_mask: bool) -> tuple[str, int, int, int]:
        """mask -> chunk -> translate -> join -> unmask. Returns (text, masked, lost, chunks)."""
        mask = self.masker.mask(text) if use_mask else MaskResult(text)
        chunks = chunk_text(mask.text, self.engine.max_chunk_chars)
        translated = await self._bounded(
            self.engine.translate([c.text for c in chunks], source, target), units=len(chunks))
        out, lost = self.masker.unmask(join_chunks(translated, chunks), mask.mapping)
        return out, mask.count, lost, len(chunks)
