"""Translation cache / reuse: a done, non-superseded Translation record for the same
parent record, field, target language and source text (SHA-256) is reused
instead of calling the translation service again."""
from __future__ import annotations

import hashlib


def source_hash(text: str | None) -> str:
    return hashlib.sha256(" ".join((text or "").split()).encode("utf-8")).hexdigest()
