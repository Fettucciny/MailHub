"""Parsing messages: header summaries, body text, HTML for faithful display, attachments."""
from __future__ import annotations

import email
import email.policy
import email.utils
import html as htmllib
import re
from email.message import EmailMessage

POLICY = email.policy.default.clone(raise_on_defect=False)

LIST_HEADERS = ("From", "To", "Cc", "Subject", "Date", "Message-ID", "Reply-To", "In-Reply-To",
                "References", "List-Unsubscribe", "Authentication-Results", "Content-Type")
HEADER_FETCH = "BODY.PEEK[HEADER.FIELDS (" + " ".join(h.upper() for h in LIST_HEADERS) + ")]"


def _safe(msg, name: str) -> str:
    try:
        v = msg.get(name)
        return str(v) if v is not None else ""
    except Exception:
        try:
            return str(msg.get_all(name, [""])[0])
        except Exception:
            return ""


def addresses(value: str) -> list[dict]:
    out = []
    for name, addr in email.utils.getaddresses([value or ""]):
        if addr or name:
            out.append({"name": name, "email": addr.lower()})
    return out


def parse_headers(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=POLICY)
    frm = addresses(_safe(msg, "From"))
    date = None
    try:
        d = email.utils.parsedate_to_datetime(_safe(msg, "Date"))
        date = d.timestamp() if d else None
    except Exception:
        pass
    auth = _safe(msg, "Authentication-Results").lower()
    ctype = _safe(msg, "Content-Type").lower()
    return {
        "subject": _safe(msg, "Subject").replace("\r", "").replace("\n", " ").strip(),
        "from_name": frm[0]["name"] if frm else "",
        "from_addr": frm[0]["email"] if frm else "",
        "to": addresses(_safe(msg, "To")),
        "cc": addresses(_safe(msg, "Cc")),
        "reply_to": _safe(msg, "Reply-To"),
        "msgid": _safe(msg, "Message-ID").strip(),
        "refs": (_safe(msg, "References") + " " + _safe(msg, "In-Reply-To")).strip(),
        "date": date,
        "list_unsub": 1 if _safe(msg, "List-Unsubscribe") else 0,
        "auth_pass": 1 if ("dkim=pass" in auth and ("dmarc=pass" in auth or "spf=pass" in auth)) else 0,
        "has_att": 1 if ("multipart/mixed" in ctype) else 0,
    }


_TAGS = re.compile(r"<(script|style|head|title)[^>]*>.*?</\1>", re.S | re.I)
_BR = re.compile(r"<\s*(br|/p|/div|/tr|/h\d|/li)\b[^>]*>", re.I)
_ANY = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t ​‌‍﻿͏]+")
_NL = re.compile(r"\n\s*\n\s*\n+")


def html_to_text(h: str) -> str:
    t = _TAGS.sub(" ", h)
    t = _BR.sub("\n", t)
    t = _ANY.sub(" ", t)
    t = htmllib.unescape(t)
    t = _WS.sub(" ", t)
    t = "\n".join(line.strip() for line in t.splitlines())
    return _NL.sub("\n\n", t).strip()


def _decode(part) -> str:
    try:
        return part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        for cs in (part.get_content_charset(), "utf-8", "gb18030", "latin-1"):
            if not cs:
                continue
            try:
                return payload.decode(cs)
            except Exception:
                continue
        return payload.decode("utf-8", "replace")


class Parsed:
    def __init__(self, raw: bytes):
        self.msg: EmailMessage = email.message_from_bytes(raw, policy=POLICY)
        self.text = ""
        self.html = ""
        self.attachments: list[dict] = []   # {index, name, type, size, cid, inline}
        self._parts: list = []
        self._walk()

    def _walk(self):
        text_parts, html_parts = [], []
        for part in self.msg.walk():
            if part.is_multipart():
                continue
            ctype = part.get_content_type()
            disp = (part.get_content_disposition() or "").lower()
            filename = part.get_filename()
            cid = (_safe(part, "Content-ID") or "").strip().strip("<>")
            is_body = disp != "attachment" and not filename
            if is_body and ctype == "text/plain":
                text_parts.append(_decode(part))
                continue
            if is_body and ctype == "text/html":
                html_parts.append(_decode(part))
                continue
            if ctype == "message/rfc822" and not filename:
                filename = "attached-message.eml"
            idx = len(self._parts)
            self._parts.append(part)
            try:
                size = len(part.get_payload(decode=True) or b"")
            except Exception:
                size = 0
            self.attachments.append({
                "index": idx, "name": filename or (f"image-{idx}" if ctype.startswith("image/") else f"part-{idx}"),
                "type": ctype, "size": size, "cid": cid,
                "inline": bool(cid) and disp != "attachment",
            })
        self.text = "\n\n".join(text_parts).strip()
        self.html = "\n".join(html_parts).strip()
        if not self.text and self.html:
            self.text = html_to_text(self.html)

    def part_bytes(self, index: int) -> tuple[bytes, str, str]:
        part = self._parts[index]
        att = self.attachments[index]
        if att["type"] == "message/rfc822":
            payload = part.get_payload()
            data = payload[0].as_bytes() if isinstance(payload, list) else bytes(part)
        else:
            data = part.get_payload(decode=True) or b""
        return data, att["type"], att["name"]

    def by_cid(self, cid: str) -> int | None:
        for a in self.attachments:
            if a["cid"] and a["cid"].lower() == cid.lower():
                return a["index"]
        return None

    def plain_for_index(self, limit: int = 20000) -> str:
        return (self.text or "")[:limit]


_IMG_TINY = re.compile(
    r"<img\b(?=[^>]*\bwidth\s*=\s*[\"']?\s*[0-3](?:px)?[\"'\s/>])(?=[^>]*\bheight\s*=\s*[\"']?\s*[0-3](?:px)?[\"'\s/>])[^>]*>",
    re.I)
_CID = re.compile(r"""(["'(])cid:([^"')\s>]+)""", re.I)
_META_CSP = re.compile(r"<meta[^>]+http-equiv\s*=\s*[\"']?content-security-policy[^>]*>", re.I)
_SCRIPT = re.compile(r"<script\b.*?</script\s*>", re.S | re.I)


_HREF = re.compile(r"(<a\b[^>]*?)\bhref\s*=", re.I)


def display_html(p: Parsed, message_id: int, links: bool = True) -> str:
    """The message's own HTML, kept as designed: scripts removed (also blocked by CSP), cid:
    images pointed at the API, tracking pixels (images 0-3 px wide and tall) dropped.
    links=False (suspicious mail): links stay visible but can't be clicked."""
    if p.html:
        h = p.html
    else:
        esc = htmllib.escape(p.text or "")
        esc = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', esc)
        h = ('<div style="font: 14px/1.5 -apple-system, Segoe UI, sans-serif; white-space: pre-wrap; '
             f'word-wrap: break-word">{esc}</div>')
    h = _SCRIPT.sub("", h)
    h = _META_CSP.sub("", h)
    h = _IMG_TINY.sub("", h)
    h = _CID.sub(lambda m: f"{m.group(1)}/api/messages/{message_id}/cid/{m.group(2)}", h)
    if not links:
        h = _HREF.sub(r"\1data-blocked-href=", h)
        h = ('<style>a[data-blocked-href]{cursor:not-allowed;text-decoration:line-through dotted}</style>' + h)
    base = '<base target="_blank">'
    if re.search(r"<head[^>]*>", h, re.I):
        h = re.sub(r"(<head[^>]*>)", r"\1" + base, h, count=1, flags=re.I)
    else:
        h = base + h
    return h


DISPLAY_CSP = ("default-src 'none'; img-src * data: blob:; media-src * data:; style-src * 'unsafe-inline'; "
               "font-src * data:; script-src 'none'; frame-src 'none'; object-src 'none'; form-action 'none'; "
               "base-uri 'self'")


def snippet(text: str, n: int = 180) -> str:
    return _WS.sub(" ", (text or "").replace("\n", " ")).strip()[:n]


def quote_for_reply(p: Parsed, sender: str, date_str: str) -> tuple[str, str]:
    """(text quote, html quote) of the original for replies and forwards."""
    text = "\n".join("> " + line for line in (p.text or "").splitlines())
    head = f"On {date_str}, {sender} wrote:"
    if p.html:
        body = p.html
        m = re.search(r"<body[^>]*>(.*)</body>", body, re.S | re.I)
        if m:
            body = m.group(1)
        body = _SCRIPT.sub("", body)
    else:
        body = "<div style='white-space:pre-wrap'>" + htmllib.escape(p.text or "") + "</div>"
    hq = (f"<div>{htmllib.escape(head)}</div><blockquote style='margin:0 0 0 .8ex;border-left:1px solid #ccc;"
          f"padding-left:1ex'>{body}</blockquote>")
    return f"{head}\n{text}", hq
