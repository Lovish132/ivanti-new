"""MockEngine - offline engine for demos.

* detect:    stop-word scoring over the enabled languages.
* translate: sentence-level glossary lookup (config/mock_glossary.yaml). PII
             placeholders are normalised for the lookup and re-inserted in
             order. Sentences not in the glossary are kept and the text is
             prefixed with "[MOCK xx->yy]" so it is obvious it was not translated.
* latency:   configurable delay so the "Translating..." state is visible.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import yaml

from ..pipeline.pii import PLACEHOLDER_RE
from .base import DetectResult, TranslationEngine

_SENT_SPLIT = re.compile(r"((?<=[.!?:])\s+)")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_GENERIC = "[[PII]]"


def _norm(s: str) -> str:
    s = PLACEHOLDER_RE.sub(_GENERIC, s)
    return re.sub(r"\s+", " ", s).strip()


class MockEngine(TranslationEngine):
    name = "mock"

    def __init__(self, glossary_file: Path, languages: list[str], latency_ms: int, chunk_chars: int):
        super().__init__(languages)
        data = yaml.safe_load(glossary_file.read_text(encoding="utf-8")) or {}
        self.latency = latency_ms / 1000.0
        self.max_chunk_chars = chunk_chars
        self.stopwords = {k: set(v) for k, v in (data.get("stopwords") or {}).items() if k in languages}
        # phrases[src][tgt][normalised sentence] -> translation
        self.phrases: dict[str, dict[str, dict[str, str]]] = {}
        for src, targets in (data.get("phrases") or {}).items():
            for tgt, pairs in (targets or {}).items():
                self.phrases.setdefault(src, {}).setdefault(tgt, {}).update(
                    {_norm(k): v for k, v in (pairs or {}).items()})
        # Reverse tables (tgt -> src) for back-translation and replies; explicit entries win.
        for src, targets in list(self.phrases.items()):
            for tgt, table in list(targets.items()):
                rev = self.phrases.setdefault(tgt, {}).setdefault(src, {})
                for k, v in list(table.items()):
                    rev.setdefault(_norm(v), k)

    async def detect(self, text: str) -> DetectResult:
        await asyncio.sleep(min(self.latency, 0.3))
        words = [w.lower() for w in _WORD.findall(text)]
        scores = {lang: sum(1 for w in words if w in sw) for lang, sw in self.stopwords.items()}
        total = sum(scores.values())
        if not total:
            return DetectResult("en", 0.3)
        lang = max(scores, key=scores.get)  # type: ignore[arg-type]
        return DetectResult(lang, round(scores[lang] / total, 2))

    def _translate_sentence(self, sentence: str, table: dict[str, str]) -> tuple[str, bool]:
        key = _norm(sentence)
        if not key:
            return sentence, True
        hit = table.get(key)
        if hit is None:
            return sentence, False
        tokens = iter(m.group(0) for m in PLACEHOLDER_RE.finditer(sentence))
        return re.sub(re.escape(_GENERIC), lambda _m: next(tokens, ""), hit), True

    def _translate_one(self, text: str, src: str, tgt: str) -> str:
        """Direct table, else pivot through English (e.g. de -> en -> it)."""
        direct = self.phrases.get(src, {}).get(tgt)
        if not direct and "en" not in (src, tgt) and self.phrases.get(src, {}).get("en") \
                and self.phrases.get("en", {}).get(tgt):
            mid, ok1 = self._lookup(text, src, "en")
            out, ok2 = self._lookup(mid, "en", tgt)
        else:
            out, ok1 = self._lookup(text, src, tgt)
            ok2 = True
        return out if ok1 and ok2 else f"[MOCK {src}->{tgt}] {out}"

    def _lookup(self, text: str, src: str, tgt: str) -> tuple[str, bool]:
        table = self.phrases.get(src, {}).get(tgt, {})
        all_known = True
        out_lines = []
        for line in text.split("\n"):
            whole, ok = self._translate_sentence(line, table)
            if ok:
                out_lines.append(whole if line.strip() else line)
                continue
            parts = _SENT_SPLIT.split(line)
            rebuilt = []
            for i, part in enumerate(parts):
                if i % 2 == 1:  # separator
                    rebuilt.append(part)
                    continue
                translated, ok = self._translate_sentence(part, table)
                all_known &= ok
                rebuilt.append(translated)
            out_lines.append("".join(rebuilt))
        return "\n".join(out_lines), all_known

    async def translate(self, texts: list[str], source_lang: str, target_lang: str) -> list[str]:
        await asyncio.sleep(self.latency)
        return [self._translate_one(t, source_lang, target_lang) if t.strip() else t for t in texts]
