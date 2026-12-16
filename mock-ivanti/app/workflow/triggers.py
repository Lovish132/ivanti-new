"""Trigger registrations - the equivalent of the Ivanti workflows the client builds.

  Incident   on-create, Source = Email          -> Flow A (inbound)
  ServiceReq on-create, Source = Email          -> Flow A (inbound)
  Journal.Email on-create, Direction = Incoming -> Flow A (inbound)

Translation / TranslationSettings never trigger (loop guard in engine.py).
Outgoing Journal.Email (agent replies) never trigger inbound translation.
"""
from __future__ import annotations

from ..flows.base import FlowContext
from ..flows.registry import registry
from .engine import Trigger, workflow_engine


async def _run_inbound(obj: str, record: dict, trace_id: str | None) -> None:
    await registry.get("inbound").execute(FlowContext(obj=obj, record=record, trace_id=trace_id))


def _source_is_email(rec: dict) -> bool:
    return (rec.get("source") or "").lower() == "email"


def _incoming(rec: dict) -> bool:
    return (rec.get("direction") or "").lower() in ("incoming", "inbound")


def register_triggers() -> None:
    workflow_engine.register(Trigger("Translate inbound Incident", "incident", _source_is_email, _run_inbound))
    workflow_engine.register(Trigger("Translate inbound ServiceReq", "servicereq", _source_is_email, _run_inbound))
    workflow_engine.register(Trigger("Translate inbound Journal.Email", "journal_email", _incoming, _run_inbound))
