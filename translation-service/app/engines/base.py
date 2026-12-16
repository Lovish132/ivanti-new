"""Engine adapter interface. Every engine implements exactly these methods;
the pipeline, API and Ivanti side never know which engine is active."""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from ..errors import ErrorCode, ServiceError
from ..logging_setup import log_event

LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "it": "Italian", "es": "Spanish",
    "nl": "Dutch", "pt": "Portuguese", "pl": "Polish", "sv": "Swedish", "da": "Danish",
    "fi": "Finnish", "no": "Norwegian", "cs": "Czech", "ro": "Romanian", "hu": "Hungarian",
}


@dataclass
class DetectResult:
    language: str
    confidence: float


class TranslationEngine(ABC):
    name: str = "base"
    #: Max characters per element sent to the engine (pipeline chunks to this).
    max_chunk_chars: int = 4500

    def __init__(self, languages: list[str]):
        self._languages = languages

    @abstractmethod
    async def detect(self, text: str) -> DetectResult: ...

    @abstractmethod
    async def translate(self, texts: list[str], source_lang: str, target_lang: str) -> list[str]:
        """Translate a batch of (already PII-masked) chunks, order preserved."""

    def supported_languages(self) -> list[str]:
        return list(self._languages)

    def is_configured(self) -> bool:
        return True

    async def aclose(self) -> None:  # pragma: no cover - optional
        return None


async def post_json_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    engine: str,
    max_retries: int,
    headers: dict[str, str],
    json: Any,
    params: dict[str, Any] | None = None,
) -> Any:
    """POST with retry on network errors, 429 and 5xx. Raises ServiceError with
    a structured code; never includes request/response text in the error."""
    last: ServiceError | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, headers=headers, json=json, params=params)
        except httpx.TimeoutException:
            last = ServiceError(ErrorCode.ENGINE_TIMEOUT, f"{engine}: engine timed out")
        except httpx.TransportError as exc:
            last = ServiceError(ErrorCode.ENGINE_UNAVAILABLE, f"{engine}: cannot reach engine ({type(exc).__name__})")
        else:
            if resp.status_code in (401, 403):
                raise ServiceError(ErrorCode.ENGINE_AUTH_FAILED,
                                   f"{engine}: engine rejected credentials (HTTP {resp.status_code})")
            if resp.status_code == 429 or resp.status_code >= 500:
                last = ServiceError(ErrorCode.ENGINE_UNAVAILABLE,
                                    f"{engine}: engine returned HTTP {resp.status_code}")
                retry_after = resp.headers.get("Retry-After")
                if retry_after and retry_after.isdigit() and attempt < max_retries:
                    await asyncio.sleep(min(int(retry_after), 5))
                    continue
            elif resp.status_code >= 400:
                raise ServiceError(ErrorCode.ENGINE_ERROR,
                                   f"{engine}: engine returned HTTP {resp.status_code} ({_error_code_of(resp)})")
            else:
                return resp.json()
        log_event("engine_retry", engine=engine, attempt=attempt + 1, error_code=last.code.value)
        if attempt < max_retries:
            await asyncio.sleep(0.5 * (2 ** attempt))
    assert last is not None
    raise last


def _error_code_of(resp: httpx.Response) -> str:
    """Extract only the engine's error *code* (no message text) for diagnostics."""
    try:
        body = resp.json()
        err = body.get("error", {}) if isinstance(body, dict) else {}
        return str(err.get("code") or err.get("type") or "unknown")
    except Exception:
        return "unknown"
