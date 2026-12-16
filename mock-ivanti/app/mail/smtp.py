"""Outgoing email over SMTP (Flow C).

Demo: Mailpit (docker compose, SMTP port 1025, web UI 8025). Go-live: point
SMTP_HOST/SMTP_PORT (+ TLS / credentials) at the client's mail relay - or, when
the ITSM tenant sends the email itself, this module is not used at all.
Uses only the Python standard library (smtplib), run in a worker thread.
"""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from ..config import get_settings


@dataclass
class SendResult:
    ok: bool
    message_id: str | None = None
    error: str | None = None


def _split(addrs: str | None) -> list[str]:
    return [a.strip() for a in (addrs or "").replace(";", ",").split(",") if a.strip()]


def _send_sync(msg: EmailMessage, recipients: list[str]) -> None:
    cfg = get_settings().smtp
    if cfg.use_ssl:
        server: smtplib.SMTP = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=cfg.timeout_seconds,
                                                context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout_seconds)
    with server:
        if cfg.use_starttls and not cfg.use_ssl:
            server.starttls(context=ssl.create_default_context())
        if cfg.username:
            server.login(cfg.username, cfg.password)
        server.send_message(msg, to_addrs=recipients)


def new_message_id() -> str:
    return make_msgid(domain=get_settings().smtp.from_address.split("@")[-1])


async def send_email(to: str, cc: str | None, subject: str, text: str, html: str,
                     message_id: str | None = None, in_reply_to: str | None = None) -> SendResult:
    cfg = get_settings().smtp
    if not cfg.enabled:
        return SendResult(False, error="SMTP disabled (SMTP_ENABLED=false)")
    msg = EmailMessage()
    msg["From"] = formataddr((cfg.from_name, cfg.from_address))
    msg["To"] = ", ".join(_split(to))
    if _split(cc):
        msg["Cc"] = ", ".join(_split(cc))
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or new_message_id()
    if in_reply_to:                                    # lets the requester's mail client thread the reply
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    recipients = _split(to) + _split(cc)
    try:
        await asyncio.to_thread(_send_sync, msg, recipients)
        return SendResult(True, message_id=msg["Message-ID"])
    except (OSError, smtplib.SMTPException) as exc:
        return SendResult(False, error=f"SMTP {cfg.host}:{cfg.port} - {type(exc).__name__}: {exc}"[:300])
