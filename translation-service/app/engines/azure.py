"""AzureTranslatorEngine - Azure AI Translator v3 REST API.

* Endpoint: EU data zone (api-eu.cognitive.microsofttranslator.com) from config.
* Headers:  Ocp-Apim-Subscription-Key, Ocp-Apim-Subscription-Region, X-ClientTraceId.
* Chunking: the pipeline splits long text into <= chunk_max_chars elements; this
  engine then batches elements into requests that respect the per-request limits
  (characters and array elements) and re-assembles results in order.
* PII placeholders are protected with Translator's dynamic dictionary markup
  so they come back verbatim.
"""
from __future__ import annotations

import re
import uuid

import httpx

from ..config import AzureCfg
from ..errors import ErrorCode, ServiceError
from ..pipeline.pii import PLACEHOLDER_RE
from .base import DetectResult, TranslationEngine, post_json_with_retry

_DICT_WRAP = '<mstrans:dictionary translation="{t}">{t}</mstrans:dictionary>'
_DICT_UNWRAP = re.compile(r'<mstrans:dictionary translation="([^"]*)">[^<]*</mstrans:dictionary>')


class AzureTranslatorEngine(TranslationEngine):
    name = "azure"

    def __init__(self, cfg: AzureCfg, languages: list[str], timeout: float, max_retries: int, chunk_chars: int):
        super().__init__(languages)
        self.cfg = cfg
        self.max_retries = max_retries
        self.max_chunk_chars = min(chunk_chars, cfg.max_chars_per_request)
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout))

    def is_configured(self) -> bool:
        return bool(self.cfg.key and self.cfg.region and self.cfg.endpoint)

    def _headers(self) -> dict[str, str]:
        if not self.is_configured():
            raise ServiceError(ErrorCode.ENGINE_NOT_CONFIGURED,
                               "azure: AZURE_TRANSLATOR_KEY / AZURE_TRANSLATOR_REGION not set")
        return {
            "Ocp-Apim-Subscription-Key": self.cfg.key,
            "Ocp-Apim-Subscription-Region": self.cfg.region,
            "Content-Type": "application/json; charset=UTF-8",
            "X-ClientTraceId": str(uuid.uuid4()),
        }

    async def _post(self, path: str, params: dict, body: list[dict]) -> list:
        data = await post_json_with_retry(
            self._client,
            self.cfg.endpoint.rstrip("/") + path,
            engine=self.name,
            max_retries=self.max_retries,
            headers=self._headers(),
            params={"api-version": self.cfg.api_version, **params},
            json=body,
        )
        if not isinstance(data, list):
            raise ServiceError(ErrorCode.ENGINE_ERROR, "azure: unexpected response shape")
        return data

    async def detect(self, text: str) -> DetectResult:
        data = await self._post("/detect", {}, [{"Text": text[:5000]}])
        try:
            lang = str(data[0]["language"]).split("-")[0].lower()
            return DetectResult(lang, float(data[0].get("score", 0.0)))
        except (KeyError, IndexError):
            raise ServiceError(ErrorCode.DETECTION_FAILED, "azure: detection result missing")

    def _batches(self, texts: list[str]) -> list[list[int]]:
        """Group element indexes so each request stays within Translator limits."""
        batches: list[list[int]] = []
        cur: list[int] = []
        size = 0
        for i, t in enumerate(texts):
            n = len(t)
            if cur and (size + n > self.cfg.max_chars_per_request or len(cur) >= self.cfg.max_elements_per_request):
                batches.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += n
        if cur:
            batches.append(cur)
        return batches

    async def translate(self, texts: list[str], source_lang: str, target_lang: str) -> list[str]:
        protected = [PLACEHOLDER_RE.sub(lambda m: _DICT_WRAP.format(t=m.group(0)), t) for t in texts]
        results: list[str] = list(texts)
        params = {"from": source_lang, "to": target_lang, "textType": "plain", "category": self.cfg.category}
        for batch in self._batches(protected):
            todo = [i for i in batch if protected[i].strip()]
            if not todo:
                continue
            data = await self._post("/translate", params, [{"Text": protected[i]} for i in todo])
            if len(data) != len(todo):
                raise ServiceError(ErrorCode.ENGINE_ERROR, "azure: result count mismatch")
            for i, item in zip(todo, data):
                try:
                    txt = item["translations"][0]["text"]
                except (KeyError, IndexError):
                    raise ServiceError(ErrorCode.ENGINE_ERROR, "azure: translation missing in response")
                results[i] = _DICT_UNWRAP.sub(lambda m: m.group(1), txt)
        return results

    async def aclose(self) -> None:
        await self._client.aclose()
