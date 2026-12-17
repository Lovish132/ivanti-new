"""Flow A2 - ON-UPDATE: Summary/Description edited after the ticket was created.

On-update trigger (Subject or Symptom changed) -> translate ONLY the changed field(s)
into the service desk language -> new DT_Translation record; the previous one for that
field and language is marked Superseded (base.py, _run_fields).

* Other languages (an agent's on-demand translation) are not re-translated automatically.
  They are shown as outdated, with the "Translate updated text" quick action (Flow B).
* The current text is read again when the workflow runs, so after several quick edits
  only the latest text is translated.
* Setting AutoRetranslateOnUpdate = false: nothing runs, every translation of the changed
  field is shown as outdated until an agent uses the quick action.
* Records keep Direction = inbound (it is the ticket's own text); RequestedBy =
  "System (update)". The Translation Log shows them as flow on_update.
"""
from __future__ import annotations

from ..ivanti_client.base import IvantiClient
from ..mapping import get_mapping
from .base import FieldJob, FlowContext, TranslationSettingsView
from .inbound import InboundFlow


class OnUpdateFlow(InboundFlow):
    name = "on_update"
    log_name = "on_update"
    title = "Re-translation after update"
    default_requester = "System (update)"

    def disabled_reason(self, s: TranslationSettingsView, ctx: FlowContext) -> str | None:
        if not s.auto_retranslate_on_update:
            return "Auto re-translate on update is OFF (the translation is shown as outdated)"
        return super().disabled_reason(s, ctx)

    async def collect_fields(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient) -> list[FieldJob]:
        ctx.record = await client.get(ctx.obj, ctx.record["rec_id"]) or ctx.record
        om = get_mapping().obj(ctx.obj)
        changed = {om.f(c) for c in ctx.payload.get("changed") or []}
        return [f for f in self.enabled_fields_for(s, ctx.obj, ctx.record) if f.tenant_field in changed]
