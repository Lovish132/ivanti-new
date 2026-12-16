"""Flow B - ON-DEMAND "Translate" quick action (agent-initiated).

The agent clicks "Translate" on an Incident/ServiceReq (or the Translate icon on
a journal entry), picks a target language and the fields. In the ITSM tenant
this is a Quick Action of type Web Request -> Web Service Connection -> response
mapped into a new DT_Translation record (see config/quick_actions.yaml).

payload:
  target_lang  - chosen in the dialog (default: agent PreferredLanguage, else service desk language)
  fields       - [{"obj": "incident", "rec_id": "...", "field": "Subject"}, ...]  (tenant field names)
  force        - true = "Re-translate": ignore the cache, supersede earlier results

Same template as Flow A: Translation records (Direction=on_demand,
RequestedBy=agent), cache/reuse, sync or async, fail-safe (original untouched).
"""
from __future__ import annotations

from ..ivanti_client.base import IvantiClient
from ..mapping import get_mapping
from ..processing_log import plog
from ..wsc.connection import WebServiceConnection
from .base import FieldJob, FlowContext, TranslationFlow, TranslationSettingsView, field_text

JOURNAL_OBJECTS = ("journal_email", "journal_note")


class OnDemandFlow(TranslationFlow):
    name = "on_demand"
    direction = "on_demand"
    title = "On-demand translation"
    implemented = True

    def disabled_reason(self, s: TranslationSettingsView, ctx: FlowContext) -> str | None:
        if (r := super().disabled_reason(s, ctx)):
            return r
        return None if s.on_demand_enabled else "On-demand translation is OFF (Translation Settings)"

    async def collect_fields(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient) -> list[FieldJob]:
        m = get_mapping()
        ticket_id = ctx.record["rec_id"]
        out: list[FieldJob] = []
        for sel in ctx.payload.get("fields") or []:
            obj, rec_id, tenant_field = sel.get("obj"), sel.get("rec_id"), sel.get("field")
            if obj not in (ctx.obj, *JOURNAL_OBJECTS):
                continue
            om = m.obj(obj)
            if tenant_field not in s.enabled_objects_fields.get(om.display_name, []):
                plog("workflow", f"{om.display_name}.{tenant_field} is not enabled for translation - skipped", "warn")
                continue
            rec = ctx.record if obj == ctx.obj and rec_id == ticket_id else await client.get(obj, rec_id)
            # A journal entry must belong to this ticket.
            if not rec or (obj in JOURNAL_OBJECTS and rec.get("parent_rec_id") != ticket_id):
                continue
            text, src = field_text(obj, rec, om.logical_of(tenant_field))
            if text:
                out.append(FieldJob(obj, rec["rec_id"], tenant_field, text, src))
        return out

    async def resolve_target_language(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient,
                                      wsc: WebServiceConnection, fields: list[FieldJob]) -> str:
        return (ctx.payload.get("target_lang") or ctx.payload.get("agent_lang") or s.service_desk_language).lower()
