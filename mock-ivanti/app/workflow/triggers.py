"""Trigger registrations - the equivalent of the Ivanti workflows the client builds.

  Incident   on-create, Source in translate_sources -> Flow A (inbound)
  ServiceReq on-create, Source in translate_sources -> Flow A (inbound)
  Journal.Email on-create, Direction = Incoming     -> Flow A (inbound)
  Incident / ServiceReq on-update, Source in translate_sources, Subject or Symptom changed
                                                    -> Flow A2 (changed fields only)

translate_sources = app.yaml workflow.translate_sources (default Email, Phone): Email = created by
the Email Listener, Phone = created by an agent from the console form.
Translation / TranslationSettings never trigger (loop guard in engine.py).
Outgoing Journal.Email (agent replies) never trigger inbound translation.
"""
from __future__ import annotations

from ..config import get_settings
from ..flows.base import FlowContext
from ..flows.registry import registry
from .engine import Trigger, workflow_engine


async def _run_inbound(obj: str, record: dict, trace_id: str | None, changed: tuple[str, ...] = ()) -> None:
    await registry.get("inbound").execute(FlowContext(obj=obj, record=record, trace_id=trace_id))


async def _run_update(obj: str, record: dict, trace_id: str | None, changed: tuple[str, ...] = ()) -> None:
    await registry.get("on_update").execute(FlowContext(obj=obj, record=record, trace_id=trace_id,
                                                        payload={"changed": list(changed)}))


def source_translatable(rec: dict) -> bool:
    """Ticket Source is in workflow.translate_sources (the trigger condition)."""
    return get_settings().workflow.translates_source(rec.get("source"))


def _incoming(rec: dict) -> bool:
    return (rec.get("direction") or "").lower() in ("incoming", "inbound")


def register_triggers() -> None:
    workflow_engine.register(Trigger("Translate inbound Incident", "incident", source_translatable, _run_inbound))
    workflow_engine.register(Trigger("Translate inbound ServiceReq", "servicereq", source_translatable, _run_inbound))
    workflow_engine.register(Trigger("Translate inbound Journal.Email", "journal_email", _incoming, _run_inbound))
    for obj, name in (("incident", "Incident"), ("servicereq", "ServiceReq")):
        workflow_engine.register(Trigger(f"Re-translate updated {name}", obj, source_translatable, _run_update,
                                         event="update", fields=("subject", "symptom")))
