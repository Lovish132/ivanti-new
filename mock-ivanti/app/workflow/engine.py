"""Workflow engine - mirrors Ivanti's on-create and on-update triggered workflows.

* Triggers are registered per business object (see triggers.py).
* Runs in the background: the record is saved and the agent/listener returns
  immediately. Workers pick jobs off a queue.
* Loop guard: objects listed in workflow.excluded_objects (the Translation
  object itself and settings) never trigger anything.
* On-update triggers list the fields they watch and fire only when the text of one of
  them really changed (Ivanti: trigger "Updated" + "Specific fields updated").
* Fail-safe: a crashing trigger is logged and never affects the ticket.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from ..config import get_settings
from ..flows.cache import source_hash
from ..mapping import get_mapping
from ..processing_log import plog
from ..trace import current_trace

log = logging.getLogger("mock-ivanti.workflow")

Condition = Callable[[dict], bool]
# (object, record, trace id, changed logical fields - empty on create)
Action = Callable[[str, dict, "str | None", "tuple[str, ...]"], Awaitable[None]]


@dataclass
class Trigger:
    name: str
    obj: str
    condition: Condition
    action: Action
    event: str = "create"                 # create | update
    fields: tuple[str, ...] = ()          # update: logical fields to watch


@dataclass
class _Job:
    trigger: Trigger
    record: dict
    trace_id: str | None
    changed: tuple[str, ...] = field(default=())


class WorkflowEngine:
    def __init__(self) -> None:
        self._triggers: dict[str, list[Trigger]] = {}
        self._queue: asyncio.Queue[_Job] | None = None
        self._workers: list[asyncio.Task] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    def register(self, trigger: Trigger) -> None:
        self._triggers.setdefault(trigger.obj, []).append(trigger)

    def triggers(self) -> list[Trigger]:
        return [t for ts in self._triggers.values() for t in ts]

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        n = get_settings().workflow.workers
        self._workers = [asyncio.create_task(self._worker(i)) for i in range(n)]

    async def stop(self) -> None:
        for w in self._workers:
            w.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)

    # Called synchronously by the tenant store after every create (tenant field names).
    def on_create(self, obj: str, tenant_record: dict) -> None:
        self._dispatch("create", obj, tenant_record)

    # Called synchronously by the tenant store after every update.
    def on_update(self, obj: str, before: dict, after: dict) -> None:
        self._dispatch("update", obj, after, before)

    def _dispatch(self, event: str, obj: str, tenant_record: dict, before: dict | None = None) -> None:
        if obj in get_settings().workflow.excluded_objects:
            return  # loop guard - Translation records never trigger translation
        triggers = [t for t in self._triggers.get(obj, []) if t.event == event]
        if not triggers or self._queue is None or self._loop is None:
            return
        om = get_mapping().obj(obj)
        record = om.to_logical(tenant_record)
        old = om.to_logical(before) if before else {}
        trace = current_trace.get()
        for t in triggers:
            changed: tuple[str, ...] = ()
            if event == "update":
                # same hash as DT_Translation.SourceHash: whitespace-only edits do not count
                changed = tuple(f for f in t.fields if source_hash(old.get(f)) != source_hash(record.get(f)))
                if not changed:
                    continue
            try:
                if not t.condition(record):
                    continue
            except Exception:
                continue
            job = _Job(t, record, trace, changed)
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is self._loop:
                self._queue.put_nowait(job)
            else:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, job)

    async def _worker(self, idx: int) -> None:
        assert self._queue is not None
        while True:
            job = await self._queue.get()
            token = current_trace.set(job.trace_id)
            try:
                plog("workflow", f"Trigger '{job.trigger.name}' fired (on-{job.trigger.event} {get_mapping().obj(job.trigger.obj).display_name}"
                                 f"{': ' + ', '.join(get_mapping().obj(job.trigger.obj).f(c) for c in job.changed) + ' changed' if job.changed else ''})", "info")
                await job.trigger.action(job.trigger.obj, job.record, job.trace_id, job.changed)
            except Exception as exc:  # fail-safe: never propagate
                log.exception("workflow trigger %s failed", job.trigger.name)
                plog("workflow", f"Trigger '{job.trigger.name}' failed: {type(exc).__name__}. Ticket untouched.", "error")
            finally:
                current_trace.reset(token)
                self._queue.task_done()


workflow_engine = WorkflowEngine()
