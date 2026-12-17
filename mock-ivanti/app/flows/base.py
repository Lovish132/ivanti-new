"""Common translation-flow interface (template method).

Every flow - A inbound, B on-demand, C outbound - runs the same steps:

    1. load TranslationSettings and check the flow is enabled
    2. collect the fields to translate                   (flow-specific)
    3. resolve the target language                       (flow-specific)
    4. create Translation records with Status=pending    (shown as "Translating...")
    5. detect source language + call the service via the Web Service Connection
       (sync, or async + polling for long text)
    6. store the result on the Translation record (done / skipped)
    7. FAIL-SAFE on any error: Status=failed, error code stored, logged;
       the original record is never modified.

Adding a flow = subclass, implement collect_fields + resolve_target_language,
register it. Steps 1, 4-7 are shared.
"""
from __future__ import annotations

import asyncio
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..config import get_settings
from ..ivanti_client.base import IvantiClient, IvantiError
from ..ivanti_client.factory import get_client
from ..mapping import get_mapping
from ..processing_log import plog
from ..wsc.connection import CallContext, WebServiceConnection, WscError
from .cache import source_hash


class PhaseNext(Exception):
    """Raised by flows that are designed but not yet implemented (HTTP 501)."""

    def __init__(self, flow: str):
        super().__init__(f"Flow '{flow}' is Phase-next")
        self.flow = flow


@dataclass
class FlowContext:
    obj: str                                   # logical object key of the target record
    record: dict[str, Any]                     # logical record
    trace_id: str | None = None
    requested_by: str | None = None            # agent (on-demand / outbound)
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class FieldJob:
    obj: str            # logical object key that owns the text
    rec_id: str
    tenant_field: str   # e.g. "Symptom" - stored in Translation.SourceField
    text: str
    source_text: str | None = None   # set when only part of the field is translated (reply without quoted history)


TICKET_OBJECTS = ("incident", "servicereq")


def is_outdated(tr: dict[str, Any], current_text: str | None) -> bool:
    """The text was edited after this Translation record was made (SourceHash no longer matches).
    Computed, not stored - so it is right even when the edit did not run any workflow."""
    return bool(tr.get("source_hash")) and not tr.get("superseded") and tr.get("direction") != "outbound" \
        and tr["source_hash"] != source_hash(current_text)


def field_text(obj: str, record: dict[str, Any], logical: str | None) -> tuple[str | None, str | None]:
    """(text to translate, source_text to store). For an incoming email body only the new
    text is translated - the quoted history stays on the email but is not sent to the engine."""
    text = record.get(logical) if logical else None
    if not text or not str(text).strip():
        return None, None
    text = str(text)
    if obj == "journal_email" and logical == "body" and (record.get("direction") or "").lower() == "incoming" \
            and get_settings().email_listener.threading.strip_quoted_history:
        from ..email_listener.threading import strip_quoted
        new = strip_quoted(text)
        if new != text.strip():
            return new, new
    return text, None


@dataclass
class FlowResult:
    status: str                       # done | partial | failed | skipped | disabled
    message: str = ""
    records: list[dict] = field(default_factory=list)
    reused: int = 0                   # served from an existing Translation record (cache)
    error_code: str | None = None


@dataclass
class TranslationSettingsView:
    master_enabled: bool
    auto_translate_inbound: bool
    auto_retranslate_on_update: bool
    service_desk_language: str
    enabled_objects_fields: dict[str, list[str]]
    on_demand_enabled: bool
    outbound_enabled: bool
    async_threshold_chars: int
    allowed_languages: list[str] = field(default_factory=list)
    preview_required: bool = True
    allow_edit_translation: bool = True
    include_original: bool = True
    include_original_position: str = "below"
    add_disclaimer: bool = True
    disclaimer_texts: dict[str, str] = field(default_factory=dict)
    request_timeout_seconds: int = 15
    cache_enabled: bool = True
    target_lang_fallback_order: list[str] = field(default_factory=list)
    rec_id: str | None = None

    @classmethod
    def from_record(cls, rec: dict[str, Any] | None) -> "TranslationSettingsView":
        d = get_settings().translation_defaults
        rec = rec or {}

        def js(key: str, default: Any) -> Any:
            raw = rec.get(key)
            if raw in (None, ""):
                return default
            try:
                return json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                return default

        fmap = js("enabled_objects_fields", json.loads(d.enabled_objects_fields))
        pick = lambda k, default: rec.get(k) if rec.get(k) is not None else default  # noqa: E731
        return cls(
            master_enabled=bool(pick("master_enabled", d.master_enabled)),
            auto_translate_inbound=bool(pick("auto_translate_inbound", d.auto_translate_inbound)),
            auto_retranslate_on_update=bool(pick("auto_retranslate_on_update", d.auto_retranslate_on_update)),
            service_desk_language=str(pick("service_desk_language", d.service_desk_language)).lower(),
            enabled_objects_fields=dict(fmap or {}),
            on_demand_enabled=bool(pick("on_demand_enabled", d.on_demand_enabled)),
            outbound_enabled=bool(pick("outbound_enabled", d.outbound_enabled)),
            async_threshold_chars=int(pick("async_threshold_chars", d.async_threshold_chars)),
            allowed_languages=[x.lower() for x in js("allowed_languages", d.allowed_languages or get_settings().languages)],
            preview_required=bool(pick("preview_required", d.preview_required)),
            allow_edit_translation=bool(pick("allow_edit_translation", d.allow_edit_translation)),
            include_original=bool(pick("include_original", d.include_original)),
            include_original_position=str(pick("include_original_position", d.include_original_position) or "below"),
            add_disclaimer=bool(pick("add_disclaimer", d.add_disclaimer)),
            disclaimer_texts=dict(js("disclaimer_texts", d.disclaimer_texts) or {}),
            request_timeout_seconds=int(pick("request_timeout_seconds", d.request_timeout_seconds) or 15),
            cache_enabled=bool(pick("cache_enabled", d.cache_enabled)),
            target_lang_fallback_order=list(js("target_lang_fallback_order", d.target_lang_fallback_order) or []),
            rec_id=rec.get("rec_id"),
        )

    def language_allowed(self, lang: str | None) -> bool:
        return bool(lang) and (not self.allowed_languages or lang.lower() in self.allowed_languages)


async def load_translation_settings(client: IvantiClient | None = None) -> TranslationSettingsView:
    client = client or get_client()
    rows = await client.query("translation_settings", top=1)
    return TranslationSettingsView.from_record(rows[0] if rows else None)


# Requests currently running (key -> Future of their FlowResult); see TranslationFlow.execute.
_INFLIGHT: dict[tuple, asyncio.Future] = {}


def _norm(t: str | None) -> str:
    return " ".join((t or "").split())


class TranslationFlow(ABC):
    name: str = "base"
    direction: str = "inbound"          # value stored in Translation.Direction
    title: str = ""
    log_name: str | None = None         # flow name in the Translation Log (default: direction)
    default_requester: str = "System"   # Translation.RequestedBy when no agent asked
    implemented: bool = True

    # ---------------------------------------------------- flow-specific hooks
    def disabled_reason(self, s: TranslationSettingsView, ctx: FlowContext) -> str | None:
        if not s.master_enabled:
            return "Translation master switch is OFF"
        return None

    @abstractmethod
    async def collect_fields(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient) -> list[FieldJob]:
        ...

    @abstractmethod
    async def resolve_target_language(self, s: TranslationSettingsView, ctx: FlowContext, client: IvantiClient,
                                      wsc: WebServiceConnection, fields: list[FieldJob]) -> str:
        ...

    # ------------------------------------------------------- shared helpers
    @staticmethod
    def enabled_fields_for(s: TranslationSettingsView, obj: str, record: dict[str, Any]) -> list[FieldJob]:
        om = get_mapping().obj(obj)
        out = []
        for tenant_field in s.enabled_objects_fields.get(om.display_name, []):
            text, src = field_text(obj, record, om.logical_of(tenant_field))
            if text:
                out.append(FieldJob(obj, record["rec_id"], tenant_field, text, src))
        return out

    @staticmethod
    async def requester_language(client: IvantiClient, parent_obj: str, parent: dict[str, Any]) -> str | None:
        """Customer PreferredLanguage of an Incident/ServiceReq (Employee or Contact)."""
        cat = (parent.get("customer_category") or "").lower()
        rec_id = parent.get("customer_rec_id")
        if not rec_id:
            return None
        for key in ("employee", "contact"):
            if cat and get_mapping().obj(key).display_name.lower() != cat:
                continue
            person = await client.get(key, rec_id)
            if person and person.get("preferred_language"):
                return str(person["preferred_language"]).lower()
        return None

    @staticmethod
    async def ticket_detected_language(client: IvantiClient, parent_rec_id: str) -> str | None:
        """Language detected on the ticket's inbound translations (no extra service call)."""
        rows = await client.query("translation", {"parent_rec_id": parent_rec_id, "direction": "inbound"},
                                  orderby="created_on")      # oldest first: what the requester wrote, not a later edit
        for r in rows:
            if r.get("source_lang"):
                return str(r["source_lang"]).lower()
        return None

    @staticmethod
    async def find_cached(client: IvantiClient, f: FieldJob, target: str) -> dict | None:
        rows = await client.query("translation", {"parent_rec_id": f.rec_id, "source_field": f.tenant_field,
                                                  "target_lang": target, "status": "done"}, orderby="created_on desc")
        h = source_hash(f.text)
        for r in rows:
            if not r.get("superseded") and r.get("source_hash") == h and r.get("translated_text"):
                return r
        return None

    async def supersede(self, client: IvantiClient, f: FieldJob, target: str) -> int:
        rows = await client.query("translation", {"parent_rec_id": f.rec_id, "source_field": f.tenant_field,
                                                  "target_lang": target})
        n = 0
        for r in rows:
            if not r.get("superseded") and r.get("status") in ("done", "failed", "skipped"):
                await client.update("translation", r["rec_id"], {"superseded": True})
                n += 1
        return n

    async def supersede_outdated(self, client: IvantiClient, f: FieldJob, target: str, keep: str) -> None:
        """Earlier translations of a ticket field whose text has since been edited."""
        rows = await client.query("translation", {"parent_rec_id": f.rec_id, "source_field": f.tenant_field,
                                                  "target_lang": target})
        n = 0
        for r in rows:
            if r["rec_id"] != keep and r.get("status") != "pending" and is_outdated(r, f.text):
                await client.update("translation", r["rec_id"], {"superseded": True})
                n += 1
        if n:
            plog("translation", f"{get_mapping().obj(f.obj).display_name}.{f.tenant_field}: text was edited - "
                                f"{n} earlier '{target}' record(s) marked Superseded", "info")

    async def _check_still_current(self, client: IvantiClient, f: FieldJob, rec: dict, target: str) -> None:
        """The ticket was edited while this translation was running: if the new text already has its
        own record, retire this one. (Otherwise it stays and is shown as outdated.)"""
        if f.obj not in TICKET_OBJECTS:
            return
        try:
            now = await client.get(f.obj, f.rec_id)
        except IvantiError:
            return                      # the result is stored; only this extra check is skipped
        text = (now or {}).get(get_mapping().obj(f.obj).logical_of(f.tenant_field) or "")
        if not now or source_hash(text) == source_hash(f.text):
            return
        rows = await client.query("translation", {"parent_rec_id": f.rec_id, "source_field": f.tenant_field,
                                                  "target_lang": target})
        newer = any(r["rec_id"] != rec["rec_id"] and not r.get("superseded") and r.get("source_hash") == source_hash(text)
                    for r in rows)
        if newer:
            await client.update("translation", rec["rec_id"], {"superseded": True})
        plog("translation", f"{get_mapping().obj(f.obj).display_name}.{f.tenant_field}: text was edited while translating - "
                            f"this result is {'marked Superseded' if newer else 'outdated'}", "warn", ref=rec["rec_id"])

    # -------------------------------------------------------------- template
    async def execute(self, ctx: FlowContext) -> FlowResult:
        if not self.implemented:
            raise PhaseNext(self.name)
        client = get_client()
        om = get_mapping().obj(ctx.obj)
        label = f"{om.display_name} {ctx.record.get('number') or ctx.record.get('rec_id', '')[:8]}"
        wsc = WebServiceConnection.for_active_env()
        try:
            s = await load_translation_settings(client)
            wsc = WebServiceConnection.for_active_env(
                timeout_override=s.request_timeout_seconds,
                ctx=CallContext(flow=self.log_name or self.direction, parent_object=om.display_name,
                                parent_rec_id=ctx.record.get("rec_id"), requested_by=ctx.requested_by))
            reason = self.disabled_reason(s, ctx)
            if reason:
                plog("workflow", f"{self.title}: not run for {label} - {reason}", "warn")
                return FlowResult("disabled", reason)
            fields = await self.collect_fields(s, ctx, client)
            if not fields:
                plog("workflow", f"{self.title}: nothing to translate on {label}", "info")
                return FlowResult("skipped", "no enabled fields with text")
            target = await self.resolve_target_language(s, ctx, client, wsc, fields)
            if not s.language_allowed(target):
                plog("workflow", f"{self.title}: target language '{target}' is not in AllowedLanguages", "warn")
                return FlowResult("disabled", f"Target language '{target}' is not allowed (Translation Settings)")
        except IvantiError as exc:
            plog("workflow", f"{self.title}: ITSM call failed for {label} - {exc.message}", "error")
            return FlowResult("failed", exc.message)
        except WscError as exc:
            plog("workflow", f"{self.title}: target language could not be resolved - {exc.code}", "error")
            return FlowResult("failed", exc.message, error_code=exc.code)

        plog("workflow", f"{self.title} started for {label}: {len(fields)} field(s) → target '{target}'"
                         f"{' (requested by ' + ctx.requested_by + ')' if ctx.requested_by else ''}", "info")

        # An identical request that is still running (double click, two tabs) is not sent
        # again: wait for it and reuse its result - no extra service call.
        force = bool(ctx.payload.get("force"))
        key = (self.name, ctx.record.get("rec_id"), target, force,
               tuple(sorted((f.rec_id, f.tenant_field, source_hash(f.text)) for f in fields)))
        running = _INFLIGHT.get(key)
        if running is not None:
            plog("translation", f"{self.title}: identical request already running for {label} - reusing its result "
                                "(no extra service call)", "info")
            res = await asyncio.shield(running)
            return FlowResult(res.status, res.message + " (identical request was already running)", res.records,
                              reused=len(res.records), error_code=res.error_code)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        fut.add_done_callback(lambda f_: f_.cancelled() or f_.exception())   # never "exception never retrieved"
        _INFLIGHT[key] = fut
        try:
            res = await self._run_fields(client, wsc, s, ctx, om, fields, target, force)
            fut.set_result(res)
            return res
        except BaseException as exc:
            fut.set_exception(exc)
            raise
        finally:
            _INFLIGHT.pop(key, None)

    async def _reuse_description(self, client: IvantiClient, ctx: FlowContext, f: FieldJob, target: str) -> dict | None:
        """The email that created the ticket has the same text as the Description: give it its
        own Translation record with the Description's translation (rule: the first email of a
        ticket is not translated twice)."""
        if f.obj != "journal_email" or ctx.obj not in ("incident", "servicereq"):
            return None
        if _norm(ctx.record.get("symptom")) != _norm(f.text):
            return None
        sym = get_mapping().obj(ctx.obj).f("symptom")
        h = source_hash(f.text)
        rows = await client.query("translation", {"parent_rec_id": ctx.record["rec_id"], "source_field": sym,
                                                  "target_lang": target, "status": "done"}, orderby="created_on desc")
        hit = next((r for r in rows if not r.get("superseded") and r.get("source_hash") == h and r.get("translated_text")), None)
        if not hit:
            return None
        return await client.create("translation", {
            "parent_object": get_mapping().obj(f.obj).display_name, "parent_rec_id": f.rec_id,
            "source_field": f.tenant_field, "source_lang": hit.get("source_lang"), "target_lang": target,
            "translated_text": hit["translated_text"], "direction": self.direction, "status": "done",
            "engine": hit.get("engine"), "char_count": len(f.text), "requested_by": ctx.requested_by or "System",
            "source_hash": h,
        })

    async def _known_source(self, client: IvantiClient, todo: list[FieldJob]) -> str | None:
        """Language already detected for exactly these texts (same field, same SHA-256) - reused
        instead of calling /v1/detect again. None when any text is new."""
        langs = set()
        for f in todo:
            h = source_hash(f.text)
            rows = await client.query("translation", {"parent_rec_id": f.rec_id, "source_field": f.tenant_field})
            hit = next((r.get("source_lang") for r in rows if r.get("source_hash") == h and r.get("source_lang")
                        and r.get("status") in ("done", "skipped")), None)
            if not hit:
                return None
            langs.add(hit)
        return langs.pop() if len(langs) == 1 else None

    async def _run_fields(self, client: IvantiClient, wsc: WebServiceConnection, s: TranslationSettingsView,
                          ctx: FlowContext, om, fields: list[FieldJob], target: str, force: bool) -> FlowResult:
        # Cache / reuse (or re-translate: supersede the previous result).
        reused: list[dict] = []
        todo: list[FieldJob] = []
        for f in fields:
            where = f"{get_mapping().obj(f.obj).display_name}.{f.tenant_field}"
            if force:
                n = await self.supersede(client, f, target)
                if n:
                    plog("translation", f"{where}: re-translate requested - {n} earlier record(s) marked Superseded", "info")
            elif s.cache_enabled and (hit := await self.find_cached(client, f, target)):
                plog("translation", f"{where}: same text already translated to '{target}' - reused record "
                                    f"(no service call)", "ok", ref=hit["rec_id"])
                await self.supersede_outdated(client, f, target, keep=hit["rec_id"])
                reused.append(hit)
                continue
            elif s.cache_enabled and (copy := await self._reuse_description(client, ctx, f, target)):
                plog("translation", f"{where}: initial email = the ticket's Description - its '{target}' translation "
                                    "reused (no service call)", "ok", ref=copy["rec_id"])
                reused.append(copy)
                continue
            todo.append(f)
        if not todo:
            return FlowResult("done", f"{len(reused)} field(s) reused from earlier translations", reused, len(reused))

        records = []
        for f in todo:
            rec = await self._store_pending(client, f, target, ctx.requested_by)
            records.append(rec)
            if f.obj in TICKET_OBJECTS:
                await self.supersede_outdated(client, f, target, keep=rec["rec_id"])

        # Translation Log Object/Record = the object that owns the text (Incident, ServiceReq,
        # Journal.Email, Journal.Notes). Detect covers all fields: the shared object if there is
        # one, else the ticket.
        owners = {(f.obj, f.rec_id) for f in todo}
        if len(owners) == 1:
            o, r = next(iter(owners))
            wsc.ctx.parent_object, wsc.ctx.parent_rec_id = get_mapping().obj(o).display_name, r

        # Language detection - at most once per text:
        #  * the ticket's own Subject/Symptom (one message): one /v1/detect on the longest text,
        #    unless the language of exactly these texts is already known;
        #  * any other text (a journal email or note): reuse its known language, otherwise let the
        #    translate call auto-detect - no separate /v1/detect call.
        tickets = ("incident", "servicereq")
        main = [f for f in todo if f.obj in tickets and f.rec_id == ctx.record.get("rec_id")]
        sources: dict[int, str | None] = {}
        try:
            if main:
                known = await self._known_source(client, main)
                if known:
                    src = known
                    plog("translation", f"Language '{src}' already detected for this text - reused (no detect call)", "info")
                else:
                    sample = "\n".join(sorted((f.text for f in main), key=len, reverse=True))[:2000]
                    det = await wsc.detect(sample, client_ref=f"{om.display_name}:{ctx.record.get('rec_id')}")
                    src = det["language"]
                    plog("translation", f"Detected language '{src}' (confidence {det.get('confidence')}) via {det.get('engine')}", "info")
                for f in main:
                    sources[id(f)] = src
            for f in todo:
                if id(f) not in sources:
                    sources[id(f)] = await self._known_source(client, [f])
                    if sources[id(f)]:
                        plog("translation", f"Language '{sources[id(f)]}' already detected for this text - reused "
                                            "(no detect call)", "info")
        except WscError as exc:
            for rec in records:
                await self.fail_safe(client, rec, exc)
            return FlowResult("failed", exc.message, records + reused, len(reused), error_code=exc.code)

        results = []
        last_err: str | None = None
        for f, rec in zip(todo, records):
            wsc.ctx.parent_object, wsc.ctx.parent_rec_id = get_mapping().obj(f.obj).display_name, f.rec_id
            r = await self._translate_field(client, wsc, s, f, rec, sources[id(f)], target)
            results.append(r)
            if r == "failed":
                last_err = rec.get("error_code") or last_err
            await self._check_still_current(client, f, rec, target)
        ok = sum(1 for r in results if r in ("done", "skipped"))
        status = "done" if ok == len(results) else ("failed" if ok == 0 else "partial")
        return FlowResult(status, f"{ok}/{len(results)} field(s) ok", records + reused, len(reused), error_code=last_err)

    async def _store_pending(self, client: IvantiClient, f: FieldJob, target: str, requested_by: str | None = None) -> dict:
        rec = await client.create("translation", {
            "parent_object": get_mapping().obj(f.obj).display_name,
            "parent_rec_id": f.rec_id,
            "source_field": f.tenant_field,
            "target_lang": target,
            "direction": self.direction,
            "status": "pending",
            "char_count": len(f.text),
            "requested_by": requested_by or self.default_requester,
            "source_hash": source_hash(f.text),
            # tickets can be edited later: keep the exact text this translation belongs to
            "source_text": f.source_text or (f.text if f.obj in TICKET_OBJECTS else None),
        })
        plog("translation", f"Translation record created for {get_mapping().obj(f.obj).display_name}.{f.tenant_field} "
                            f"(Status=pending, {len(f.text)} chars)", "info", ref=rec.get("rec_id"))
        return rec

    async def _translate_field(self, client: IvantiClient, wsc: WebServiceConnection, s: TranslationSettingsView,
                               f: FieldJob, rec: dict, source: str | None, target: str) -> str:
        """source None: the translate call auto-detects the language (no separate detect call)."""
        where = f"{get_mapping().obj(f.obj).display_name}.{f.tenant_field}"
        if source is not None and source == target:
            await client.update("translation", rec["rec_id"], {"status": "skipped", "source_lang": source})
            plog("translation", f"{where}: already in '{target}' - Status=skipped", "ok", ref=rec["rec_id"])
            return "skipped"
        if source is not None and not s.language_allowed(source):
            await client.update("translation", rec["rec_id"], {
                "status": "skipped", "source_lang": source,
                "error_message": f"Source language '{source}' is not in AllowedLanguages"})
            plog("translation", f"{where}: source language '{source}' not allowed - Status=skipped", "warn", ref=rec["rec_id"])
            return "skipped"
        t0 = time.perf_counter()
        try:
            client_ref = f"{where}:{f.rec_id}"
            if len(f.text) > s.async_threshold_chars:
                res = await self._call_async(client, wsc, f, rec, source, target, client_ref)
            else:
                res = await wsc.translate(f.text, target, source, client_ref=client_ref)
            if source is None:
                src = (res.get("source_lang") or "").lower()
                plog("translation", f"Detected language '{src}' (auto-detected by the translate call) via {res.get('engine')}",
                     "info", ref=rec["rec_id"])
                if res.get("skipped") or src == target:
                    await client.update("translation", rec["rec_id"], {"status": "skipped", "source_lang": src})
                    plog("translation", f"{where}: already in '{target}' - Status=skipped", "ok", ref=rec["rec_id"])
                    return "skipped"
                if not s.language_allowed(src):
                    await client.update("translation", rec["rec_id"], {
                        "status": "skipped", "source_lang": src,
                        "error_message": f"Source language '{src}' is not in AllowedLanguages"})
                    plog("translation", f"{where}: source language '{src}' not allowed - Status=skipped", "warn", ref=rec["rec_id"])
                    return "skipped"
            await client.update("translation", rec["rec_id"], {
                "status": "done", "source_lang": res["source_lang"], "target_lang": res["target_lang"],
                "translated_text": res["translated_text"], "engine": res["engine"],
                "error_code": None, "error_message": None,
            })
            plog("translation", f"{where}: {res['source_lang']}→{res['target_lang']} via {res['engine']} "
                                f"in {int((time.perf_counter() - t0) * 1000)} ms - Status=done", "ok", ref=rec["rec_id"])
            return "done"
        except WscError as exc:
            rec["source_lang"] = source
            await self.fail_safe(client, rec, exc)
            return "failed"
        except IvantiError as exc:
            plog("translation", f"{where}: could not store result in the ITSM tenant - {exc.message}", "error", ref=rec["rec_id"])
            return "failed"

    async def _call_async(self, client: IvantiClient, wsc: WebServiceConnection, f: FieldJob, rec: dict,
                          source: str, target: str, client_ref: str) -> dict:
        cfg = get_settings().workflow
        job = await wsc.translate_async(f.text, target, source, client_ref=client_ref)
        await client.update("translation", rec["rec_id"], {"job_id": job["job_id"]})
        plog("translation", f"Long text ({len(f.text)} chars, above async threshold) - POST /v1/translate/async, "
                            f"job {job['job_id'][:8]} queued; polling GET /v1/jobs/{{id}}", "info", ref=rec["rec_id"])
        deadline = time.monotonic() + cfg.async_poll_max_seconds
        while time.monotonic() < deadline:
            await asyncio.sleep(cfg.async_poll_interval_seconds)
            st = await wsc.get_job(job["job_id"])
            if st["status"] == "done":
                return st["result"]
            if st["status"] == "failed":
                err = st.get("error") or {}
                raise WscError(err.get("code", "JOB_FAILED"), err.get("message", "async job failed"))
        raise WscError("ASYNC_TIMEOUT", f"Async job not finished within {cfg.async_poll_max_seconds:g}s")

    async def fail_safe(self, client: IvantiClient, rec: dict, exc: WscError) -> None:
        """Mark the Translation record failed. The original ticket is left untouched."""
        rec["error_code"] = exc.code
        try:
            await client.update("translation", rec["rec_id"], {
                "status": "failed", "error_code": exc.code, "error_message": exc.message[:500],
                "source_lang": rec.get("source_lang"),
            })
        except IvantiError as ierr:
            plog("translation", f"Fail-safe could not update Translation record - {ierr.message}", "error")
        plog("translation", f"FAIL-SAFE: {rec.get('parent_object')}.{rec.get('source_field')} - {exc.code}: "
                            f"{exc.message}. Original saved untranslated; ticket untouched.", "error",
             ref=rec.get("rec_id"))

    def info(self) -> dict:
        return {"name": self.name, "title": self.title, "direction": self.direction, "implemented": self.implemented}
