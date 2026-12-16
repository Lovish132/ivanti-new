"""JSON logging - METADATA ONLY.

`log_event` accepts only whitelisted keys, so translated or source text can
never end up in the logs, even by accident.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

ALLOWED_KEYS = {
    "request_id", "client_ref", "job_id", "key_id", "engine", "source_lang", "target_lang",
    "detected", "char_count", "chunks", "pii_masked", "pii_lost", "latency_ms", "status",
    "error_code", "http_status", "method", "path", "attempt", "mode", "source", "direction", "back_translate",
}

logger = logging.getLogger("translation-service")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "meta", {}))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.handlers[:] = [handler]
    logger.setLevel(level.upper())
    logger.propagate = False


def log_event(event: str, level: int = logging.INFO, **meta) -> None:
    safe = {k: v for k, v in meta.items() if k in ALLOWED_KEYS and v is not None}
    logger.log(level, event, extra={"meta": safe})
