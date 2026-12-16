"""Boundary-aware chunking for long text.

Splits on paragraphs, then sentences, then whitespace, then (last resort)
hard cuts, so every chunk is <= max_chars. Separators are kept so the
translated chunks can be re-joined with the original layout.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_LEVELS = [
    re.compile(r"(\n\s*\n)"),                  # paragraphs
    re.compile(r"((?<=[.!?])\s+|\n+)"),        # sentences / lines
    re.compile(r"(\s+)"),                      # words
]


@dataclass
class Chunk:
    text: str
    sep: str  # separator that followed this chunk in the source


def _split_keep(text: str, rx: re.Pattern) -> list[tuple[str, str]]:
    parts = rx.split(text)
    return [(parts[i], parts[i + 1] if i + 1 < len(parts) else "") for i in range(0, len(parts), 2)]


def _units(text: str, sep: str, max_chars: int, level: int = 0) -> list[tuple[str, str]]:
    if len(text) <= max_chars:
        return [(text, sep)]
    if level >= len(_LEVELS):
        pieces = [text[i:i + max_chars] for i in range(0, len(text), max_chars)]
        return [(p, "") for p in pieces[:-1]] + [(pieces[-1], sep)]
    out: list[tuple[str, str]] = []
    subs = _split_keep(text, _LEVELS[level])
    for idx, (t, s) in enumerate(subs):
        tail = sep if idx == len(subs) - 1 else ""
        out.extend(_units(t, s + tail, max_chars, level + 1))
    return out


def chunk_text(text: str, max_chars: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for t, s in _units(text, "", max_chars):
        if chunks and len(chunks[-1].text) + len(chunks[-1].sep) + len(t) <= max_chars:
            chunks[-1].text += chunks[-1].sep + t
            chunks[-1].sep = s
        else:
            chunks.append(Chunk(t, s))
    return chunks


def join_chunks(translated: list[str], chunks: list[Chunk]) -> str:
    return "".join(t + c.sep for t, c in zip(translated, chunks))
