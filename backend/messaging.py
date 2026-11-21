"""Outbound WhatsApp via Twilio. Every message is also logged for the dashboard.

Phones starting with 'sim:' belong to the dashboard's simulated chat and are never
sent to Twilio. If Twilio is not configured, messages are only logged.
"""
import logging
from pathlib import Path

from .config import settings, ts
from .db import get_conn

log = logging.getLogger(__name__)
_client = None
MAX_BODY = 1590  # WhatsApp/Twilio body limit is 1600 chars


def _twilio():
    global _client
    if _client is None:
        from twilio.rest import Client
        _client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    return _client


def public_file_url(path: Path | str | None) -> str | None:
    """Public URL Twilio can fetch a generated file from (served under /files)."""
    if not path:
        return None
    rel = Path(path).resolve().relative_to(settings.data_dir.resolve()).as_posix()
    return f"{settings.public_base_url}/files/{rel}" if settings.public_base_url else f"/files/{rel}"


def send_whatsapp(to: str, text: str, media: list[Path | str] | None = None) -> str:
    """Send text (+ optional files) to a WhatsApp number. Returns the delivery status."""
    if not to:
        return "skipped: no recipient"
    text = text if len(text) <= MAX_BODY else text[: MAX_BODY - 3] + "..."
    media_urls = [public_file_url(m) for m in (media or [])]
    if to.startswith("sim:") or not settings.twilio_enabled:
        status = "simulated"
    else:
        sendable = [u for u in media_urls if u and u.startswith("https://")]
        if media_urls and not sendable:
            log.warning("PUBLIC_BASE_URL is not an https URL; sending %s without attachments", to)
        try:
            msg = _twilio().messages.create(
                from_=settings.twilio_whatsapp_from, to=to, body=text, media_url=sendable or None)
            status = f"sent:{msg.sid}"
        except Exception as e:  # Twilio errors should never crash the agent
            log.exception("Twilio send failed")
            status = f"failed: {e}"[:300]
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO messages(phone, direction, body, media_url, status, created_at) VALUES (?,?,?,?,?,?)",
            (to, "out", text, ",".join(u for u in media_urls if u) or None, status, ts()))
    return status


def log_inbound(phone: str, body: str, media_url: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO messages(phone, direction, body, media_url, status, created_at) VALUES (?,?,?,?,?,?)",
            (phone, "in", body, media_url, "received", ts()))
