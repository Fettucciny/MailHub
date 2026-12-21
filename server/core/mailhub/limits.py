"""How much can be attached to one mail, per account, so a mail the provider would refuse is stopped while it is written.

Attachment sizes are before encoding (base64 adds about 37%). The providers' SMTP servers announce the size of the whole
encoded mail (EHLO SIZE, read 2026-12-21): Gmail 35.9 MB = 25 MB attached; iCloud 28.3 MB = 20 MB. Microsoft announces
157 MB for everyone but refuses less: Outlook.com documents 25 MB, Microsoft 365 takes 35 MB encoded by default
(an organisation can change it).
"""
from __future__ import annotations

import re
import smtplib

MB = 1_000_000
MAILHUB_MAX = 40 * MB      # what fits in one request to this server (client_max_size in main.py) once encoded
MICROSOFT = ("illinois", "microsoft365")
_TOO_BIG = re.compile(r"\b5\.3\.4\b|\b5\.2\.3\b|too (large|big)|exceed\w*[^.]{0,60}\bsize|size[^.]{0,60}\bexceed", re.I)


def attach_limit(acct) -> tuple[int, str]:
    """(bytes that can be attached, whose limit it is; "" when it is only MailHub's own)."""
    preset = acct["preset"] or ""
    domain = (acct["email"] or "").lower().rpartition("@")[2]
    if preset == "gmail" or domain in ("gmail.com", "googlemail.com"):
        return 25 * MB, "Gmail"
    if preset == "icloud" or domain in ("icloud.com", "me.com", "mac.com"):
        return 20 * MB, "iCloud"
    if preset == "outlook" or domain in ("outlook.com", "hotmail.com", "live.com", "msn.com"):
        return 25 * MB, "Outlook"
    if preset == "illinois" or domain.endswith("illinois.edu"):
        return 25 * MB, "Illinois"
    if preset in MICROSOFT:
        return 25 * MB, "Microsoft 365"
    return MAILHUB_MAX, ""


def too_big(size: int, acct) -> str | None:
    limit, who = attach_limit(acct)
    if size <= limit:
        return None
    return (f"Too big for {who or 'MailHub'}: {size / MB:.1f} MB attached, and the limit is {limit // MB} MB. "
            "Remove something and try again.")


def send_error(e: Exception, acct) -> str:
    """Why a send failed, readable when the provider refused the mail for its size."""
    code = getattr(e, "smtp_code", None)
    detail = getattr(e, "smtp_error", None)
    text = detail.decode(errors="replace") if isinstance(detail, bytes) else str(detail or e)
    if (code in (523, 552) and not re.search(r"quota|storage|mailbox (is )?full", text, re.I)) or _TOO_BIG.search(text):
        _, who = attach_limit(acct)
        return f"{who or 'The mail server'} refused this message because it's too big. Remove an attachment and try again."
    if isinstance(e, smtplib.SMTPResponseException):
        return f"Sending failed: {code} {text}"
    return f"Sending failed: {e}"
