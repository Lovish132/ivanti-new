"""Demo processing log (Email Listener + workflow steps). Metadata only: ids,
languages, sizes, statuses - never email or translated text."""
from __future__ import annotations

import logging

from sqlalchemy import select

from .db import SessionLocal
from .models import ProcessingLog
from .tenant.store import utcnow
from .trace import current_trace

log = logging.getLogger("mock-ivanti")


def plog(stage: str, message: str, level: str = "info", ref: str | None = None, trace_id: str | None = None) -> None:
    trace_id = trace_id or current_trace.get()
    with SessionLocal() as ses:
        ses.add(ProcessingLog(trace_id=trace_id, ts=utcnow(), stage=stage, level=level, message=message[:1000], ref=ref))
        ses.commit()
    log.log(logging.ERROR if level == "error" else logging.INFO, "[%s] %s %s", stage, message, f"trace={trace_id}")


def read(trace_id: str | None = None, after_id: int = 0, limit: int = 200) -> list[dict]:
    with SessionLocal() as ses:
        q = select(ProcessingLog).where(ProcessingLog.id > after_id)
        if trace_id:
            q = q.where(ProcessingLog.trace_id == trace_id).order_by(ProcessingLog.id)
        else:
            q = q.order_by(ProcessingLog.id.desc())
        rows = ses.execute(q.limit(limit)).scalars().all()
        return [{"id": r.id, "trace_id": r.trace_id, "ts": r.ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "stage": r.stage,
                 "level": r.level, "message": r.message, "ref": r.ref} for r in rows]
