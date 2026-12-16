"""Engine selection: TRANSLATION_ENGINE=grok|azure|mock. Nothing else changes."""
from __future__ import annotations

from ..config import Settings
from .azure import AzureTranslatorEngine
from .base import TranslationEngine
from .grok import GrokEngine
from .mock import MockEngine


def create_engine(s: Settings) -> TranslationEngine:
    common = dict(languages=s.languages, chunk_chars=s.limits.chunk_max_chars)
    if s.engine.active == "grok":
        return GrokEngine(s.grok, timeout=s.engine.timeout_seconds, max_retries=s.engine.max_retries, **common)
    if s.engine.active == "azure":
        return AzureTranslatorEngine(s.azure, timeout=s.engine.timeout_seconds,
                                     max_retries=s.engine.max_retries, **common)
    return MockEngine(s.resolve_path(s.mock.glossary_file), latency_ms=s.mock.latency_ms, **common)
