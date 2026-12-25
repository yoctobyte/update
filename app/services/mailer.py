"""Outgoing mail through an SMTP provider. Without credentials nothing is sent."""
import json
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from ..config import Config

logger = logging.getLogger(__name__)

ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def _town() -> dict:
    try:
        return json.loads(Config.town_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def site_name() -> str:
    town = _town()
    return town.get("site_name") or town.get("contact", {}).get("name") or "de redactie"


def editors() -> str:
    """Address of the editors: sender of all mail and receiver of notifications."""
    return Config.MAIL_FROM or _town().get("contact", {}).get("email") or ""


def enabled() -> bool:
    return bool(Config.SMTP_USER and Config.SMTP_PASSWORD and editors())


def valid(address: str | None) -> bool:
    return bool(address and len(address) <= 200 and ADDRESS.fullmatch(address))


def send(to: str, subject: str, body: str) -> bool:
    """Send one plain text mail; False when it did not go out."""
    if not enabled() or not valid(to):
        return False
    sender = editors()
    msg = EmailMessage()
    msg["From"] = formataddr((f"Redactie {site_name()}", sender))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[1])
    msg["Auto-Submitted"] = "auto-generated"  # no out-of-office replies
    msg.set_content(body)
    try:
        with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=20,
                          local_hostname=sender.split("@")[1]) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        # The class and code only: server texts can repeat the address.
        logger.error("Mail not sent: %s %s", type(exc).__name__, getattr(exc, "smtp_code", ""))
        return False
    return True
