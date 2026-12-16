"""Email threading - which existing ticket an inbound email belongs to, and which part of
its body is new.

All matching rules live here (patterns come from config/app.yaml -> email_listener.threading)
so they can be adapted to the real tenant without touching the listener.

  match_existing_ticket(subject, headers) -> TicketMatch | None
      a) In-Reply-To / References header -> a stored outbound Message-ID (Journal.Email.MessageId)
      b) subject patterns, case-insensitive, first match wins
      A match counts only if the record exists.

  strip_quoted(body) -> the new text only (quoted history removed); the full raw body is
      stored on the Journal.Email, only the new text is translated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import get_settings
from ..ivanti_client.base import IvantiClient
from ..mapping import get_mapping

# Label used in the ticket reference -> logical object
LABELS = {"incident": "incident", "service request": "servicereq", "servicereq": "servicereq", "sr": "servicereq"}


@dataclass
class TicketMatch:
    obj: str                 # logical key: incident | servicereq
    record: dict
    how: str                 # "header" | "subject"
    detail: str              # e.g. "In-Reply-To <...>" or "subject '[Incident #10011]'"


def _message_ids(headers: dict | None) -> list[str]:
    """Message-IDs from In-Reply-To and References, most specific first."""
    headers = {k.lower(): v for k, v in (headers or {}).items() if v}
    ids: list[str] = []
    for key in ("in-reply-to", "references"):
        for mid in re.findall(r"<[^<>\s]+>", headers.get(key, "")):
            if mid not in ids:
                ids.append(mid)
        if headers.get(key) and not re.search(r"<[^<>\s]+>", headers[key]):   # bare id without <>
            bare = headers[key].strip()
            if bare not in ids:
                ids.append(bare)
    if headers.get("references"):          # References: the LAST id is the direct parent
        refs = re.findall(r"<[^<>\s]+>", headers["references"])
        ids = ids[:1] + [r for r in reversed(refs) if r not in ids[:1]]
    return ids


async def match_existing_ticket(client: IvantiClient, subject: str, headers: dict | None = None) -> TicketMatch | None:
    cfg = get_settings().email_listener.threading
    m = get_mapping()
    # a) headers -> stored Message-ID of an email we sent (or received)
    if cfg.match_headers:
        for mid in _message_ids(headers):
            for j in await client.query("journal_email", {"message_id": mid}, top=1):
                pom = m.by_display(j.get("parent_category") or "")
                if pom and pom.key in ("incident", "servicereq"):
                    rec = await client.get(pom.key, j["parent_rec_id"])
                    if rec:
                        return TicketMatch(pom.key, rec, "header", f"In-Reply-To/References {mid}")
    # b) subject patterns (first that finds an existing record wins)
    for pat in cfg.subject_patterns:
        for hit in re.finditer(pat, subject or "", re.I):
            label = (hit.groupdict().get("type") or "incident").strip().lower()
            obj = LABELS.get(label, "incident")
            number = int(hit.group("number"))
            rec = await client.find_one(obj, {"number": number})
            if rec:
                return TicketMatch(obj, rec, "subject", f"subject '{hit.group(0)}'")
    return None


# ------------------------------------------------------------------ quoted history
_CUT_MARKERS = [
    r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$",
    r"^\s*-{2,}\s*Ursprüngliche Nachricht\s*-{2,}\s*$",
    r"^\s*-{2,}\s*Message d'origine\s*-{2,}\s*$",
    r"^\s*-{5,}\s*Forwarded message\s*-{5,}\s*$",
    r"^\s*_{10,}\s*$",                                      # Outlook separator line
    r"^\s*On .{1,200}wrote:\s*$",
    r"^\s*Am .{1,200}schrieb.{0,80}:\s*$",
    r"^\s*Le .{1,200}a écrit\s*:\s*$",
    r"^\s*Il giorno .{1,200}ha scritto:\s*$",
    r"^\s*El .{1,200}escribió:\s*$",
    r"^\s*Op .{1,200}schreef.{0,80}:\s*$",
    r"^\s*(From|Von|De|Da|Van|Od)\s*:\s*.+$",             # start of a quoted header block
]
_CUT_RE = [re.compile(p, re.I) for p in _CUT_MARKERS]


def strip_quoted(body: str) -> str:
    """Keep only what the sender wrote on top: drop '>' lines and everything from the first
    quote marker ("On ... wrote:", "Am ... schrieb", "-----Original Message-----", a From:/Von:
    header block ...). Falls back to the full text if nothing would be left."""
    lines = (body or "").replace("\r\n", "\n").split("\n")
    kept: list[str] = []
    for line in lines:
        if any(rx.match(line) for rx in _CUT_RE):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    text = "\n".join(kept).strip()
    return text or (body or "").strip()


def ticket_label(obj: str) -> str:
    return "Service Request" if obj == "servicereq" else "Incident"
