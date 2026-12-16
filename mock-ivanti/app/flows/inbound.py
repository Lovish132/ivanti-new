"""Flow A - INBOUND (implemented).

Requester email -> Email Listener -> Incident (+ Journal.Email) -> on-create
trigger -> translate enabled fields into the service desk language -> Translation
records shown beside the original. Fail-safe: Status=failed, ticket untouched.
"""
from __future__ import annotations

from ..ivanti_client.base import IvantiClient
from ..mapping import get_mapping
from ..processing_log import plog
from ..wsc.connection import WebServiceConnection
from .base import FieldJob, FlowContext, TranslationFlow, TranslationSettingsView, _norm


class InboundFlow(TranslationFlow):
    name = "inbound"
    direction = "inbound"
    title = "Inbound translation"

    def disabled_reason(self, s: TranslationSettingsView, ctx: FlowContext) -> str | None:
        if (r := super().disabled_reason(s, ctx)):
            return r
        if not s.auto_translate_inbound:
            return "Auto-translate (inbound) is OFF"
        display = get_mapping().obj(ctx.obj).display_name
        if not s.enabled_objects_fields.get(display):
            return f"{display} has no fields enabled for translation"
        return None

    async def collect_fields(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient) -> list[FieldJob]:
        fields = self.enabled_fields_for(s, ctx.obj, ctx.record)
        if ctx.obj in ("journal_email", "journal_note") and fields:
            # The email that CREATED the ticket is already translated via the
            # parent's fields (Subject/Symptom) - don't translate it twice.
            parent_om = get_mapping().by_display(ctx.record.get("parent_category", ""))
            parent = await client.get(parent_om.key, ctx.record["parent_rec_id"]) if parent_om else None
            if parent:
                parent_texts = {_norm(f.text) for f in self.enabled_fields_for(s, parent_om.key, parent)}
                dupes = [f for f in fields if _norm(f.text) in parent_texts]
                if dupes:
                    plog("workflow", f"Journal.Email: {', '.join(d.tenant_field for d in dupes)} identical to "
                                     f"{parent_om.display_name} fields (initial email) - not translated twice", "info")
                fields = [f for f in fields if f not in dupes]
        return fields

    async def resolve_target_language(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient,
                                      wsc: WebServiceConnection, fields: list[FieldJob]) -> str:
        return s.service_desk_language
