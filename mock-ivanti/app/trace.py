"""Correlation id carried through listener -> tenant -> workflow (demo processing log)."""
from __future__ import annotations

from contextvars import ContextVar

current_trace: ContextVar[str | None] = ContextVar("current_trace", default=None)
TRACE_HEADER = "X-Correlation-Id"
