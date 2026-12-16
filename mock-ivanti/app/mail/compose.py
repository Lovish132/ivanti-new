"""Build the outgoing email for Flow C: subject with ticket token, translated
body, optional machine-translation disclaimer (in the target language) and the
agent's original text above or below. Plain text + simple HTML."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

from ..config import get_settings

LANG_NAMES = {"en": "English", "de": "Deutsch", "fr": "Français", "it": "Italiano", "es": "Español",
              "nl": "Nederlands", "pt": "Português", "pl": "Polski", "sv": "Svenska", "da": "Dansk", "fi": "Suomi"}


_PREFIX_RE = re.compile(r"^\s*(RE|AW|SV|TR|FW|FWD|WG|R|RIF)\s*:\s*", re.I)
_TOKEN_RE = re.compile(r"\[\s*(Incident|Service Request)\s*#\s*\d+\s*\]", re.I)


def subject_for(mode: str, subject: str, number: int | str, obj: str = "incident") -> str:
    """mode: reply | reply_all | forward | new -> e.g. "RE: [Incident #10011] <original summary>".
    Never duplicates RE:/FW: or the ticket reference (old tokens anywhere in the subject are removed)."""
    o = get_settings().outbound
    label = "Service Request" if obj == "servicereq" else "Incident"
    token = o.ticket_token_format.format(label=label, number=number)
    base = (subject or "").strip()
    while True:                                   # "RE: AW: RE: x" -> "x"
        new = _PREFIX_RE.sub("", base, count=1)
        if new == base:
            break
        base = new
    base = re.sub(r"\s{2,}", " ", _TOKEN_RE.sub("", base)).strip(" -")
    fmt = {"forward": o.subject_forward_format, "new": o.subject_new_format}.get(mode, o.subject_reply_format)
    return fmt.format(subject=base, number=number, token=token, label=label).strip()


def text_to_html(text: str) -> str:
    """Plain text (as saved on the Journal.Email) -> simple HTML, used by Retry send."""
    return ("<div style=\"font-family:Segoe UI,Arial,sans-serif\">"
            + "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in (text or "").split("\n\n")) + "</div>")


@dataclass
class ComposedEmail:
    text: str
    html: str


def compose(body: str, *, original: str | None = None, original_lang: str | None = None,
            position: str = "below", disclaimer: str | None = None) -> ComposedEmail:
    """body = text that is sent (translated, or the original when not translated)."""
    parts_text: list[str] = []
    parts_html: list[str] = []

    def block(t: str) -> str:
        return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in t.split("\n\n"))

    orig_text = orig_html = ""
    if original:
        label = f"----- Original message ({LANG_NAMES.get(original_lang or '', (original_lang or '').upper())}) -----"
        orig_text = f"{label}\n{original}"
        orig_html = (f'<div style="color:#555;border-top:1px solid #ccc;margin-top:12px;padding-top:8px">'
                     f'<p><i>{html.escape(label)}</i></p>{block(original)}</div>')

    if original and position == "above":
        parts_text.append(orig_text)
        parts_html.append(orig_html)
    parts_text.append(body)
    parts_html.append(block(body))
    if disclaimer:
        parts_text.append(f"-- {disclaimer}")
        parts_html.append(f'<p style="color:#777;font-size:12px"><i>{html.escape(disclaimer)}</i></p>')
    if original and position != "above":
        parts_text.append(orig_text)
        parts_html.append(orig_html)

    return ComposedEmail("\n\n".join(parts_text), "<div style=\"font-family:Segoe UI,Arial,sans-serif\">"
                         + "".join(parts_html) + "</div>")
