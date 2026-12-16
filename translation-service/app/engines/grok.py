"""GrokEngine - any OpenAI-compatible chat-completions API (default: xAI Grok).
base_url, model and api_key come from config (grok.*)."""
from __future__ import annotations

import json
import re

import httpx

from ..config import GrokCfg
from ..errors import ErrorCode, ServiceError
from .base import LANGUAGE_NAMES, DetectResult, TranslationEngine, post_json_with_retry

# Prompts live in config/service.yaml (grok.prompts). The ticket text is wrapped
# in <ticket_text> tags; a tag of that name inside the text is neutralised so an
# email cannot close the data block early and smuggle in instructions.
_TAG_RE = re.compile(r"<\s*/?\s*ticket_text\s*>", re.I)


def _fill(template: str, **values: str) -> str:
    """Literal placeholder replacement ({src}, {tgt}, {text}); other braces stay as they are."""
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


def _neutralise(text: str) -> str:
    return _TAG_RE.sub(lambda m: m.group(0).replace("<", "‹").replace(">", "›"), text)


# Wrapping an LLM sometimes adds around the translation. Removed only when the source
# text does not itself start/end that way, so real content is never touched.
_QUOTES = {'"': '"', "'": "'", "`": "`", "“": "”", "„": "“", "«": "»", "‚": "‘", "‘": "’"}
_PREAMBLE_RE = re.compile(
    r"^\s*(?:sure[,!.]?\s*)?(?:here(?:'s| is)(?: the| your)?[^\n:]{0,40}translation[^\n:]{0,40}"
    r"|(?:the )?translation(?: \([^)\n]{0,30}\))?(?: into [^\n:]{1,20})?)\s*:\s*\n?", re.I)
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n?\s*```\s*$", re.S)


def _clean_output(text: str, source: str = "") -> str:
    """Drop wrapper tags, a "Here is the translation:" preamble, a code fence and stray
    wrapping quotes/backticks the model added. Content, line breaks and signatures stay."""
    out = _TAG_RE.sub("", text).strip()
    src = (source or "").strip()
    if (m := _FENCE_RE.match(out)) and not src.startswith("```"):
        out = m.group(1).strip()
    if not _PREAMBLE_RE.match(src):
        out = _PREAMBLE_RE.sub("", out, count=1).strip()
    for _ in range(2):   # e.g. quotes inside backticks
        if out and out[0] in _QUOTES and not src.startswith(out[0]):
            close = _QUOTES[out[0]]
            out = out[1:]
            if out.endswith(close) and not src.endswith(close):
                out = out[:-1]
            out = out.strip()
        elif out and out[-1] in _QUOTES.values() and not src.endswith(out[-1]) and out.count(out[-1]) == 1:
            out = out[:-1].strip()
    return out


class GrokEngine(TranslationEngine):
    name = "grok"

    def __init__(self, cfg: GrokCfg, languages: list[str], timeout: float, max_retries: int, chunk_chars: int):
        super().__init__(languages)
        self.cfg = cfg
        self.max_retries = max_retries
        self.max_chunk_chars = chunk_chars
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout))

    def is_configured(self) -> bool:
        return bool(self.cfg.api_key and self.cfg.base_url and self.cfg.model)

    async def _chat(self, system: str, user: str) -> str:
        if not self.is_configured():
            raise ServiceError(ErrorCode.ENGINE_NOT_CONFIGURED, "grok: GROK_API_KEY / GROK_BASE_URL / GROK_MODEL not set")
        data = await post_json_with_retry(
            self._client,
            self.cfg.base_url.rstrip("/") + "/chat/completions",
            engine=self.name,
            max_retries=self.max_retries,
            headers={"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"},
            json={
                "model": self.cfg.model,
                "temperature": self.cfg.temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
        )
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ServiceError(ErrorCode.ENGINE_ERROR, "grok: unexpected response shape")

    async def detect(self, text: str) -> DetectResult:
        p = self.cfg.prompts
        content = await self._chat(p.detect_system, _fill(p.detect_user, text=_neutralise(text[: p.detect_max_chars])))
        try:
            obj = json.loads(re.search(r"\{.*\}", content, re.S).group(0))  # type: ignore[union-attr]
            return DetectResult(str(obj["language"]).lower()[:2], float(obj.get("confidence", 0.9)))
        except Exception:
            m = re.search(r"\b([a-z]{2})\b", content.lower())
            if not m:
                raise ServiceError(ErrorCode.DETECTION_FAILED, "grok: could not parse detection result")
            return DetectResult(m.group(1), 0.5)

    async def translate(self, texts: list[str], source_lang: str, target_lang: str) -> list[str]:
        p = self.cfg.prompts
        system = _fill(p.translate_system, src=LANGUAGE_NAMES.get(source_lang, source_lang),
                       tgt=LANGUAGE_NAMES.get(target_lang, target_lang))
        out = []
        for t in texts:
            if not t.strip():
                out.append(t)
                continue
            out.append(_clean_output(await self._chat(system, _fill(p.translate_user, text=_neutralise(t))), t))
        return out

    async def aclose(self) -> None:
        await self._client.aclose()
