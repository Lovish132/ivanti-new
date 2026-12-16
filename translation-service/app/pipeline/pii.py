"""PII masking: replace emails, phone numbers, IBAN/account numbers with
placeholders ([[PII_1]], [[PII_2]], ...) before translation and restore them after.
Patterns come from config (pii.patterns)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import PiiPattern

PLACEHOLDER_RE = re.compile(r"\[\[\s*PII_(\d+)\s*\]\]")


@dataclass
class MaskResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)  # "[[PII_1]]" -> original

    @property
    def count(self) -> int:
        return len(self.mapping)


class PiiMasker:
    def __init__(self, patterns: list[PiiPattern]):
        self._patterns = [(p.name, re.compile(p.regex)) for p in patterns]

    def mask(self, text: str) -> MaskResult:
        result = MaskResult(text=text)
        counter = 0

        def _sub(match: re.Match) -> str:
            nonlocal counter
            counter += 1
            token = f"[[PII_{counter}]]"
            result.mapping[token] = match.group(0)
            return token

        for _name, rx in self._patterns:
            result.text = rx.sub(_sub, result.text)
        return result

    @staticmethod
    def unmask(text: str, mapping: dict[str, str]) -> tuple[str, int]:
        """Restore placeholders. Returns (text, number_of_lost_placeholders).
        If the engine dropped a placeholder, the original value is appended so
        no information is lost."""
        seen: set[str] = set()

        def _sub(match: re.Match) -> str:
            token = f"[[PII_{match.group(1)}]]"
            if token in mapping:
                seen.add(token)
                return mapping[token]
            return match.group(0)

        restored = PLACEHOLDER_RE.sub(_sub, text)
        lost = [v for k, v in mapping.items() if k not in seen]
        if lost:
            restored = f"{restored}\n[{', '.join(lost)}]"
        return restored, len(lost)
