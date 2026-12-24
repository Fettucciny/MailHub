"""The Unsubscribe button: leaves a mailing list the way its own mail says to (List-Unsubscribe, RFC 2369 and 8058).

"one-click": the server posts to the list's https address, as the mail asks for with List-Unsubscribe-Post.
"mail": the list wants a mail; it is sent from the account that got the newsletter.
"link": only a web page; the app opens it in the browser.
The address comes from a stranger's mail, so it is only ever contacted when the user presses the button, over https, at a
public address (never this network), without following redirects or sending anything about the user.
"""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import parse_qs, unquote, urlsplit

SCHEMA = """CREATE TABLE IF NOT EXISTS unsubscribed (
  user_id INTEGER NOT NULL, sender TEXT NOT NULL, how TEXT, ts REAL NOT NULL, PRIMARY KEY(user_id, sender));"""
TIMEOUT = 20


def options(msg) -> dict | None:
    """{"how": "one-click"|"mail"|"link", "url"|"mailto": ...} from the mail's headers; None: not a mailing list."""
    head = str(msg.get("List-Unsubscribe") or "")
    urls = [re.sub(r"\s+", "", u) for u in re.findall(r"<([^<>]+)>", head)]
    if not urls and re.match(r"\s*(https?:|mailto:)", head, re.I):
        urls = [re.sub(r"\s+", "", head.split(",")[0])]
    web = next((u for u in urls if u.lower().startswith("https://")), None)
    mailto = next((u for u in urls if u.lower().startswith("mailto:")), None)
    if web and "one-click" in str(msg.get("List-Unsubscribe-Post") or "").lower():
        return {"how": "one-click", "url": web}
    if mailto and "@" in mailto:
        return {"how": "mail", "mailto": mailto}
    return {"how": "link", "url": web} if web else None


def _public(host: str, port: int) -> str:
    """An address of the host, if every one of them is on the public internet."""
    found = {x[4][0] for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not found or any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise RuntimeError("the list's address isn't on the public internet")
    return sorted(found, key=lambda a: ":" in a)[0]


class _Pinned(http.client.HTTPSConnection):
    """Connects to the address that was checked (a second lookup could answer something else)."""

    def __init__(self, host, port, address):
        super().__init__(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
        self._address = address

    def connect(self):
        s = socket.create_connection((self._address, self.port), TIMEOUT)
        self.sock = self._context.wrap_socket(s, server_hostname=self.host)


def one_click(url: str) -> None:
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise RuntimeError("the list's address isn't https")
    try:
        port = u.port or 443
        c = _Pinned(u.hostname, port, _public(u.hostname, port))
        try:
            c.request("POST", (u.path or "/") + (f"?{u.query}" if u.query else ""), "List-Unsubscribe=One-Click",
                      {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "MailHub"})
            status = c.getresponse().status
        finally:
            c.close()
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise RuntimeError(f"the list's server didn't answer ({type(e).__name__})") from None
    if status >= 300:
        raise RuntimeError(f"the list's server refused (HTTP {status})")


def mail(acct, mailto: str) -> EmailMessage:
    """The mail a mailto: unsubscribe address asks for: only its address, subject and text are taken from the link."""
    address, _, query = mailto[7:].partition("?")
    q = {k.lower(): v[0] for k, v in parse_qs(query).items()}
    address = unquote(address).strip()
    if not re.fullmatch(r"[^\s<>,;\"]+@[^\s<>,;\"]+", address):
        raise RuntimeError("the list's unsubscribe address isn't valid")
    m = EmailMessage()
    m["From"] = formataddr((acct["name"] or "", acct["email"]))
    m["To"] = address
    m["Subject"] = re.sub(r"[\r\n]+", " ", q.get("subject") or "unsubscribe")[:300]
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain=acct["email"].split("@")[-1])
    m.set_content((q.get("body") or "unsubscribe")[:1000])
    return m


def remember(db, user_id: int, sender: str, how: str) -> None:
    db.x("INSERT OR REPLACE INTO unsubscribed(user_id, sender, how, ts) VALUES(?,?,?,?)",
         (user_id, sender.lower(), how, time.time()))


def when(db, user_id: int, sender: str) -> float | None:
    r = db.one("SELECT ts FROM unsubscribed WHERE user_id=? AND sender=?", (user_id, (sender or "").lower()))
    return r["ts"] if r else None
