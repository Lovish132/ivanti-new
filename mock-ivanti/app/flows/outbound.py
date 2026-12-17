"""Flow C - OUTBOUND "Reply with translation" (agent -> requester).

Interactive, like the ITSM email form:
  1. draft()      - email form defaults: From/To/Cc/Subject ("RE: ... [Incident #n]"), target
                    language + the reason it was chosen (fallback order from settings)
  2. preview()    - agent's text -> translation (sync, or async job above the threshold)
  3. back_translate() - the (edited) translation back into the agent's language
  4. send()       - Save = Send: Journal.Email (Direction=Outgoing, final body) + SMTP +
                    DT_Translation (Direction=outbound, SourceText=agent original,
                    MachineText, Edited, SentLang). The original is never lost.

Outgoing Journal.Email records never trigger the inbound workflow.
Fail-safe: if translation fails the agent chooses "Send original text" or "Cancel";
both are logged, and a failed Translation record is kept for the audit trail.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..config import get_settings
from ..ivanti_client.base import IvantiClient
import asyncio
import time

from ..mail.compose import compose, subject_for, text_to_html
from ..mail.smtp import new_message_id, send_email
from ..mapping import get_mapping
from ..processing_log import plog
from ..wsc.connection import CallContext, WebServiceConnection, WscError
from .base import FieldJob, FlowContext, TranslationFlow, TranslationSettingsView, load_translation_settings
from .cache import source_hash

# Short-lived cache of preview / back-translate results (same text + languages -> no new
# service call while the agent re-opens the preview), plus in-flight dedupe (double click).
PREVIEW_TTL_SECONDS = 600
_PREVIEW_CACHE: dict[tuple, tuple[float, dict]] = {}
_PREVIEW_INFLIGHT: dict[tuple, asyncio.Future] = {}

REASONS = {
    "requester_profile": "from customer profile (PreferredLanguage)",
    "ticket_detected": "detected from the ticket's inbound email",
    "service_desk": "service desk language (no other source)",
}


class OutboundError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class Agent:
    name: str
    lang: str
    rec_id: str | None = None


class OutboundFlow(TranslationFlow):
    name = "outbound"
    direction = "outbound"
    title = "Outbound reply translation"
    implemented = True
    interactive = True   # driven by the email form, not by a trigger

    def disabled_reason(self, s: TranslationSettingsView, ctx: FlowContext) -> str | None:
        if (r := super().disabled_reason(s, ctx)):
            return r
        return None if s.outbound_enabled else "Outbound reply translation is OFF (Translation Settings)"

    # The template's collect/resolve hooks are not used by the interactive email form.
    async def collect_fields(self, s, ctx, client) -> list[FieldJob]:  # pragma: no cover
        return []

    async def resolve_target_language(self, s, ctx, client, wsc, fields) -> str:  # pragma: no cover
        lang, _reason, _src = await self.resolve_target(s, client, ctx.obj, ctx.record)
        return lang

    # ------------------------------------------------------------ helpers
    def _wsc(self, s: TranslationSettingsView, obj: str, rec_id: str | None, agent: Agent,
             log_object: str | None = None) -> WebServiceConnection:
        """Object column of the Translation Log: the object the text belongs to - Journal.Email for
        replies, Journal.Notes for customer-visible notes. Record = the ticket (the email or note
        does not exist yet while previewing)."""
        return WebServiceConnection.for_active_env(
            timeout_override=s.request_timeout_seconds,
            ctx=CallContext(flow="outbound", parent_object=get_mapping().obj(log_object or "journal_email").display_name,
                            parent_rec_id=rec_id, requested_by=agent.name))

    @staticmethod
    async def _cached_call(key: tuple, use_cache: bool, call) -> tuple[dict, bool]:
        """(result, served_from_cache). Identical concurrent calls share one service call."""
        now = time.monotonic()
        if use_cache and key in _PREVIEW_CACHE and now - _PREVIEW_CACHE[key][0] < PREVIEW_TTL_SECONDS:
            return _PREVIEW_CACHE[key][1], True
        if key in _PREVIEW_INFLIGHT:
            return await asyncio.shield(_PREVIEW_INFLIGHT[key]), True
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        fut.add_done_callback(lambda f_: f_.cancelled() or f_.exception())
        _PREVIEW_INFLIGHT[key] = fut
        try:
            res = await call()
            fut.set_result(res)
            _PREVIEW_CACHE[key] = (time.monotonic(), res)
            return res, False
        except BaseException as exc:
            fut.set_exception(exc)
            raise
        finally:
            _PREVIEW_INFLIGHT.pop(key, None)

    async def resolve_target(self, s: TranslationSettingsView, client: IvantiClient, obj: str,
                             record: dict) -> tuple[str, str, str]:
        """Walk TargetLangFallbackOrder. Returns (lang, human reason, source key)."""
        for step in s.target_lang_fallback_order or ["requester_profile", "ticket_detected", "service_desk"]:
            lang = None
            if step == "requester_profile":
                lang = await self.requester_language(client, obj, record)
            elif step == "ticket_detected":
                lang = await self.ticket_detected_language(client, record["rec_id"])
                if not lang:
                    # inbound translations of the ticket's emails
                    for j in await client.query("journal_email", {"parent_rec_id": record["rec_id"]}):
                        lang = await self.ticket_detected_language(client, j["rec_id"])
                        if lang:
                            break
            elif step == "service_desk":
                lang = s.service_desk_language
            if lang and s.language_allowed(lang):
                return lang.lower(), REASONS.get(step, step), step
        return s.service_desk_language, REASONS["service_desk"], "service_desk"

    async def draft(self, client: IvantiClient, obj: str, record: dict, agent: Agent, mode: str,
                    journal_rec_id: str | None) -> dict[str, Any]:
        s = await load_translation_settings(client)
        cfg = get_settings()
        journal = await client.get("journal_email", journal_rec_id) if journal_rec_id else None
        sd_addr = cfg.smtp.from_address.lower()
        listener_addr = cfg.email_listener.service_desk_address.lower()
        own = {sd_addr, listener_addr, cfg.email_listener.service_request_address.lower()} - {""}
        customer_email = record.get("customer_email")
        if not customer_email and record.get("customer_rec_id"):
            for key in ("employee", "contact"):
                p = await client.get(key, record["customer_rec_id"])
                if p:
                    customer_email = p.get("email")
                    break
        to, cc, body = "", "", ""
        if mode in ("reply", "reply_all"):
            to = (journal or {}).get("from_address") or customer_email or ""
            if journal and (journal.get("direction") or "").lower() == "outgoing":
                to = journal.get("to_address") or customer_email or ""
            if mode == "reply_all" and journal:
                others = [a.strip() for a in ((journal.get("to_address") or "") + "," + (journal.get("cc_address") or "")).split(",")
                          if a.strip() and a.strip().lower() not in own and a.strip().lower() != to.lower()]
                cc = ", ".join(others)
        elif mode == "forward":
            if journal:
                body = (f"\n\n---------- Forwarded message ----------\nFrom: {journal.get('from_address')}\n"
                        f"Date: {journal.get('created_on')}\nSubject: {journal.get('subject')}\n\n{journal.get('body') or ''}")
        else:  # new (Add > Email)
            to = customer_email or ""
        subject = subject_for(mode, (journal or {}).get("subject") or record.get("subject") or "", record.get("number"), obj)
        target, reason, source_key = await self.resolve_target(s, client, obj, record)
        reason_disabled = self.disabled_reason(s, FlowContext(obj, record))
        return {
            "mode": mode, "from": f"{cfg.smtp.from_name} <{cfg.smtp.from_address}>", "to": to, "cc": cc,
            "subject": subject, "body": body, "journal_rec_id": journal_rec_id,
            "agent_lang": agent.lang, "target_lang": target, "target_reason": reason, "target_source": source_key,
            "translate_default": reason_disabled is None and target != agent.lang,
            "outbound_disabled_reason": reason_disabled,
            "settings": {
                "preview_required": s.preview_required, "allow_edit_translation": s.allow_edit_translation,
                "include_original": s.include_original, "include_original_position": s.include_original_position,
                "add_disclaimer": s.add_disclaimer, "async_threshold_chars": s.async_threshold_chars,
                "allowed_languages": s.allowed_languages, "disclaimer_texts": s.disclaimer_texts,
            },
        }

    async def preview(self, client: IvantiClient, obj: str, rec_id: str, agent: Agent, text: str,
                      target: str, source: str | None, force: bool = False, log_object: str | None = None) -> dict:
        s = await load_translation_settings(client)
        if (r := self.disabled_reason(s, FlowContext(obj, {"rec_id": rec_id}))):
            raise OutboundError(409, r)
        if not s.language_allowed(target):
            raise OutboundError(400, f"Target language '{target}' is not allowed (Translation Settings)")
        wsc = self._wsc(s, obj, rec_id, agent, log_object)
        ref = f"outbound-preview:{rec_id}"
        if len(text) > s.async_threshold_chars:
            job = await wsc.translate_async(text, target, source, client_ref=ref)
            plog("translation", f"Reply preview: {len(text)} chars above async threshold - job {job['job_id'][:8]} "
                                f"queued (requested by {agent.name})", "info", ref=rec_id)
            return {"status": "pending", "job_id": job["job_id"]}
        key = ("preview", source_hash(text), target, source or "")
        res, cached = await self._cached_call(key, s.cache_enabled and not force,
                                              lambda: wsc.translate(text, target, source, client_ref=ref))
        if cached:
            plog("translation", f"Reply preview: same text already translated to '{target}' - reused (no service call)",
                 "ok", ref=rec_id)
        else:
            plog("translation", f"Reply preview: {res['source_lang']}→{res['target_lang']} via {res['engine']} "
                                f"({len(text)} chars, requested by {agent.name})", "ok", ref=rec_id)
        return {"status": "done", **res, "cached": cached}

    async def preview_job(self, client: IvantiClient, obj: str, rec_id: str, agent: Agent, job_id: str) -> dict:
        s = await load_translation_settings(client)
        st = await self._wsc(s, obj, rec_id, agent).get_job(job_id)
        if st["status"] == "done":
            return {"status": "done", **st["result"]}
        if st["status"] == "failed":
            err = st.get("error") or {}
            raise WscError(err.get("code", "JOB_FAILED"), err.get("message", "async job failed"))
        return {"status": "pending", "job_id": job_id}

    async def back_translate(self, client: IvantiClient, obj: str, rec_id: str, agent: Agent, text: str,
                             from_lang: str, to_lang: str, log_object: str | None = None) -> dict:
        s = await load_translation_settings(client)
        wsc = self._wsc(s, obj, rec_id, agent, log_object)
        key = ("back", source_hash(text), from_lang, to_lang)
        res, cached = await self._cached_call(key, s.cache_enabled, lambda: wsc.translate(
            text, to_lang, from_lang, client_ref=f"outbound-back:{rec_id}", operation="back_translate"))
        plog("translation", f"Back-translation {from_lang}→{to_lang} "
                            f"{'reused (no service call)' if cached else 'via ' + str(res['engine'])} (requested by {agent.name})",
             "info", ref=rec_id)
        return {**res, "cached": cached}

    # ------------------------------------------------------------ shared by Send and customer-visible notes
    def _prepare(self, s: TranslationSettingsView, obj: str, record: dict, agent: Agent, p: dict) -> dict:
        """Validate the form against the settings and build the final text (translation
        [+ disclaimer] [+ original above/below]). Same rules for emails and notes."""
        original = (p.get("body") or "").strip()
        if not original:
            raise OutboundError(400, "Message is empty")
        translate = bool(p.get("translate"))
        send_original = bool(p.get("send_original"))       # chosen in the "Translation unavailable" dialog
        final = (p.get("translated_text") or "").strip()
        machine = (p.get("machine_text") or "").strip()
        target = (p.get("target_lang") or "").lower()
        source = (p.get("source_lang") or agent.lang or s.service_desk_language).lower()
        # Target = the language already written in: nothing to translate. Save/send as written
        # (no disclaimer, no duplicated "original", no Translation record).
        same_language = translate and not send_original and bool(target) and target == source
        if same_language:
            translate = False

        if translate and not send_original:
            if (r := self.disabled_reason(s, FlowContext(obj, record))):
                raise OutboundError(409, r)
            if not final:
                raise OutboundError(400, "Preview the translation before sending" if s.preview_required
                                    else "Translation missing")
            edited = bool(machine) and " ".join(final.split()) != " ".join(machine.split())
            if edited and not s.allow_edit_translation:
                raise OutboundError(400, "Editing the translated text is not allowed (Translation Settings)")
        else:
            edited = False

        translated = translate and not send_original
        sent_lang = target if translated else source
        body_sent = final if translated else original
        opt = lambda k, default: default if p.get(k) is None else p.get(k)  # noqa: E731 - form value, else setting
        include_original = translated and bool(opt("include_original", s.include_original))
        position = p.get("include_original_position") or s.include_original_position
        disclaimer = None
        if translated and bool(opt("add_disclaimer", s.add_disclaimer)):
            disclaimer = s.disclaimer_texts.get(target) or s.disclaimer_texts.get("en")
        mail = compose(body_sent, original=original if include_original else None, original_lang=source,
                       position=position, disclaimer=disclaimer)
        return {"original": original, "translate": translate, "send_original": send_original, "final": final,
                "same_language": same_language,
                "machine": machine, "target": target, "source": source, "edited": edited,
                "translated": translated, "sent_lang": sent_lang, "mail": mail}

    async def _audit(self, client: IvantiClient, parent_key: str, parent_rec_id: str, agent: Agent, q: dict,
                     p: dict) -> dict:
        """Keep the agent's original - and the machine output - on a Translation record (audit)."""
        m = get_mapping()
        return await client.create("translation", {
            "parent_object": m.obj(parent_key).display_name, "parent_rec_id": parent_rec_id,
            "source_field": m.obj(parent_key).f("body"), "source_lang": q["source"], "target_lang": q["target"],
            "translated_text": q["final"] if q["translated"] else None, "direction": "outbound",
            "status": "done" if q["translated"] else "failed",
            "engine": p.get("engine"),
            "error_code": None if q["translated"] else (p.get("error_code") or "SENT_ORIGINAL"),
            "error_message": None if q["translated"] else "Translation unavailable - agent sent the original text",
            "char_count": len(q["original"]), "requested_by": agent.name, "edited": q["edited"],
            "sent_lang": q["sent_lang"], "source_text": q["original"], "machine_text": q["machine"] or None,
            "source_hash": source_hash(q["original"]),
        })

    # ------------------------------------------------------------ Save = Send
    async def send(self, client: IvantiClient, obj: str, record: dict, agent: Agent, p: dict) -> dict:
        s = await load_translation_settings(client)
        m = get_mapping()
        to = (p.get("to") or "").strip()
        if not to:
            raise OutboundError(400, "To is required")
        q = self._prepare(s, obj, record, agent, p)
        mail, translated, sent_lang = q["mail"], q["translated"], q["sent_lang"]

        cfg = get_settings()
        # Threading: our Message-ID is stored, and a reply references the email it answers.
        message_id = new_message_id()
        in_reply_to = None
        if p.get("reply_to_journal"):
            src = await client.get("journal_email", p["reply_to_journal"])
            if src and src.get("parent_rec_id") == record["rec_id"]:
                in_reply_to = src.get("message_id")
        journal = await client.create("journal_email", {
            "category": "Email", "subject": p.get("subject") or "", "body": mail.text,
            "from_address": cfg.smtp.from_address, "to_address": to, "cc_address": p.get("cc") or None,
            "direction": "Outgoing", "translate_before_send": q["translate"], "send_status": "Draft",
            "parent_rec_id": record["rec_id"], "parent_category": m.obj(obj).display_name,
            "created_by": agent.name, "message_id": message_id, "in_reply_to": in_reply_to,
        })
        res = await send_email(to, p.get("cc"), p.get("subject") or "", mail.text, mail.html,
                               message_id=message_id, in_reply_to=in_reply_to)
        status = "Sent" if res.ok else "Failed"
        await client.update("journal_email", journal["rec_id"], {"send_status": status})
        if res.ok:
            plog("outbound", f"Email sent by {agent.name} to {to} in '{sent_lang}' "
                             f"({'translated' if translated else 'original text'}) - Journal.Email SendStatus=Sent",
                 "ok", ref=journal["rec_id"])
        else:
            plog("outbound", f"Email saved but SMTP delivery failed - {res.error}", "error", ref=journal["rec_id"])

        tr = None
        if q["translate"]:
            tr = await self._audit(client, "journal_email", journal["rec_id"], agent, q, p)
            if q["send_original"]:
                plog("outbound", f"FAIL-SAFE: translation unavailable - {agent.name} sent the original text "
                                 f"({p.get('error_code') or 'n/a'})", "warn", ref=journal["rec_id"])
        return {"journal_rec_id": journal["rec_id"], "send_status": status, "smtp_error": res.error,
                "sent_lang": sent_lang, "translated": translated, "edited": q["edited"], "same_language": q["same_language"],
                "translation_rec_id": (tr or {}).get("rec_id")}

    async def retry_send(self, client: IvantiClient, obj: str, record: dict, agent: Agent, journal_rec_id: str) -> dict:
        """Resend a failed outgoing email exactly as saved (the already-approved text). No translation call."""
        j = await client.get("journal_email", journal_rec_id)
        if not j or j.get("parent_rec_id") != record["rec_id"]:
            raise OutboundError(404, "Email not found on this record")
        if (j.get("direction") or "").lower() != "outgoing" or j.get("send_status") != "Failed":
            raise OutboundError(409, "Only failed outgoing emails can be resent")
        res = await send_email(j.get("to_address") or "", j.get("cc_address"), j.get("subject") or "",
                               j.get("body") or "", text_to_html(j.get("body") or ""),
                               message_id=j.get("message_id"), in_reply_to=j.get("in_reply_to"))
        status = "Sent" if res.ok else "Failed"
        await client.update("journal_email", journal_rec_id, {"send_status": status})
        plog("outbound", f"Retry send by {agent.name}: {'delivered - SendStatus=Sent' if res.ok else 'failed again - ' + str(res.error)}"
                         " (saved text, no new translation)", "ok" if res.ok else "error", ref=journal_rec_id)
        return {"journal_rec_id": journal_rec_id, "send_status": status, "smtp_error": res.error}

    # ------------------------------------------------------------ notes (Journal.Notes)
    @staticmethod
    def notes_translation_enabled(s: TranslationSettingsView) -> bool:
        body = get_mapping().obj("journal_note").f("body")
        return body in s.enabled_objects_fields.get(get_mapping().obj("journal_note").display_name, [])

    async def save_note(self, client: IvantiClient, obj: str, record: dict, agent: Agent, p: dict) -> dict:
        """Add > Note. Internal notes are saved as written. Customer-visible notes may be
        translated before saving with the same rules as Reply with translation."""
        s = await load_translation_settings(client)
        m = get_mapping()
        visible = bool(p.get("customer_visible"))
        p = {**p, "translate": bool(p.get("translate")) and visible}     # internal notes: never translated
        if p["translate"] and not p.get("send_original") and not self.notes_translation_enabled(s):
            raise OutboundError(409, "Journal.Notes is not enabled for translation (Translation Settings)")
        q = self._prepare(s, obj, record, agent, p)
        note = await client.create("journal_note", {
            "category": "Notes", "subject": "Note to customer" if visible else "Internal note",
            "body": q["mail"].text, "customer_visible": visible,
            "parent_rec_id": record["rec_id"], "parent_category": m.obj(obj).display_name, "created_by": agent.name,
        })
        tr = None
        if q["translate"]:
            tr = await self._audit(client, "journal_note", note["rec_id"], agent, q, p)
        if q["send_original"]:
            plog("outbound", f"FAIL-SAFE: translation unavailable - note saved untranslated by {agent.name} "
                             f"({p.get('error_code') or 'n/a'})", "warn", ref=note["rec_id"])
        else:
            plog("outbound", f"Note added by {agent.name} ({'customer-visible' if visible else 'internal'}"
                             f"{', translated to ' + q['target'] if q['translated'] else ''}"
                             f"{', already in ' + q['target'] + ' - saved as written' if q['same_language'] else ''})",
                 "ok", ref=note["rec_id"])
        return {"note_rec_id": note["rec_id"], "customer_visible": visible, "translated": q["translated"],
                "same_language": q["same_language"],
                "sent_lang": q["sent_lang"], "edited": q["edited"], "saved_untranslated": q["send_original"],
                "translation_rec_id": (tr or {}).get("rec_id")}

    async def log_cancel(self, obj: str, rec_id: str, agent: Agent, error_code: str | None) -> None:
        plog("outbound", f"Translation unavailable ({error_code or 'n/a'}) - {agent.name} cancelled the reply; "
                         "nothing was sent", "warn", ref=rec_id)
