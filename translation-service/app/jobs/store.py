"""Async translation jobs (long text).

Job metadata and results are persisted in SQLite and purged after jobs.ttl_seconds.
The source text is held in memory only for the duration of the job.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import DateTime, String, Text, create_engine, delete, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from ..config import Settings
from ..errors import ErrorCode, ServiceError
from ..logging_setup import log_event
from ..models import ErrorBody, JobResponse, TranslateRequest, TranslateResponse
from ..pipeline.pipeline import TranslationPipeline


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "translation_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    client_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _now() -> datetime:
    return datetime.now(timezone.utc)


class JobStore:
    def __init__(self, settings: Settings, pipeline: TranslationPipeline):
        self.s = settings
        self.pipeline = pipeline
        url = settings.service.db_url
        if url.startswith("sqlite:///"):
            Path(url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
        self.db = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
        Base.metadata.create_all(self.db)
        self._sem = asyncio.Semaphore(settings.jobs.max_concurrent)
        self._tasks: set[asyncio.Task] = set()

    def _update(self, job_id: str, **fields) -> None:
        with Session(self.db) as ses:
            job = ses.get(Job, job_id)
            if job:
                for k, v in fields.items():
                    setattr(job, k, v)
                job.updated_at = _now()
                ses.commit()

    def submit(self, req: TranslateRequest, request_id: str) -> str:
        job_id = str(uuid.uuid4())
        with Session(self.db) as ses:
            ses.add(Job(id=job_id, status="queued", client_ref=req.client_ref, created_at=_now(), updated_at=_now()))
            ses.commit()
        task = asyncio.create_task(self._run(job_id, req, request_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        log_event("job_queued", request_id=request_id, job_id=job_id, client_ref=req.client_ref,
                  char_count=len(req.text), target_lang=req.target_lang)
        return job_id

    async def _run(self, job_id: str, req: TranslateRequest, request_id: str) -> None:
        async with self._sem:
            self._update(job_id, status="running")
            try:
                # Long text: allow one engine timeout per chunk-batch plus headroom.
                res = await asyncio.wait_for(self.pipeline.translate(req, request_id),
                                             timeout=self.s.engine.request_timeout_seconds * 4)
                self._update(job_id, status="done", result_json=res.model_dump_json())
                log_event("job_done", job_id=job_id, request_id=request_id, status="done")
            except asyncio.TimeoutError:
                err = ServiceError(ErrorCode.REQUEST_TIMEOUT)
                self._fail(job_id, err, request_id)
            except ServiceError as err:
                self._fail(job_id, err, request_id)
            except Exception:  # never leave a job hanging
                self._fail(job_id, ServiceError(ErrorCode.INTERNAL_ERROR), request_id)

    def _fail(self, job_id: str, err: ServiceError, request_id: str) -> None:
        self._update(job_id, status="failed", error_json=json.dumps(err.to_dict(request_id)["error"]))
        log_event("job_failed", job_id=job_id, request_id=request_id, status="failed", error_code=err.code.value)

    def get(self, job_id: str) -> JobResponse:
        self.purge()
        with Session(self.db) as ses:
            job = ses.get(Job, job_id)
            if not job:
                raise ServiceError(ErrorCode.JOB_NOT_FOUND, f"Job '{job_id}' not found or expired")
            return JobResponse(
                job_id=job.id, status=job.status,  # type: ignore[arg-type]
                created_at=job.created_at, updated_at=job.updated_at,
                result=TranslateResponse.model_validate_json(job.result_json) if job.result_json else None,
                error=ErrorBody.model_validate_json(job.error_json) if job.error_json else None,
            )

    def purge(self) -> None:
        cutoff = _now() - timedelta(seconds=self.s.jobs.ttl_seconds)
        with Session(self.db) as ses:
            ses.execute(delete(Job).where(Job.updated_at < cutoff))
            ses.commit()

    def count_active(self) -> int:
        with Session(self.db) as ses:
            return len(ses.execute(select(Job.id).where(Job.status.in_(["queued", "running"]))).all())
