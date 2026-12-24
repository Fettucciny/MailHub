"""Drafts: a mail being written is saved here as the user types, and can be finished in any MailHub app.

They live on this server, not in the mail providers' Drafts folders (which would get a new copy with every save and
can't say which mail a draft answers). Undo send works through them too: a sent mail stays a hidden draft (`sending`)
until it has really gone out, so Undo, or a send that fails, brings it back as it was.
"""
from __future__ import annotations

import base64
import re
import time

from . import mime

SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, account_id INTEGER,
  rcpt_to TEXT, cc TEXT, bcc TEXT, subject TEXT, html TEXT, quote TEXT, mode TEXT, source_id INTEGER,
  include_attachments INTEGER NOT NULL DEFAULT 1, rev INTEGER NOT NULL DEFAULT 1, sending INTEGER, error TEXT,
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS drafts_user ON drafts(user_id, updated DESC);
CREATE TABLE IF NOT EXISTS draft_files (
  id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL REFERENCES drafts(id) ON DELETE CASCADE, name TEXT, type TEXT,
  size INTEGER, data BLOB);
"""
MODES = ("new", "reply", "replyall", "forward")
MAX_FILES = 41_000_000
_SIG = re.compile(r"(?:<br\s*/?>\s*)?<div[^>]*class=[\"']?mh-signature[\"']?[^>]*>", re.I)


class Conflict(RuntimeError):
    """Saved from another device since this one loaded it."""


class Drafts:
    def __init__(self, app):
        self.db = app.db
        self.hub = app.hub
        with self.db.lock:
            self.db.conn.executescript(SCHEMA)

    def _own(self, user_id: int, did: int):
        r = self.db.one("SELECT * FROM drafts WHERE id=? AND user_id=?", (did, user_id))
        if r is None:
            raise KeyError("draft not found")
        return r

    def _tell(self, user_id: int) -> None:
        self.hub.publish(user_id, {"type": "drafts"})

    def list(self, user_id: int) -> list[dict]:
        rows = self.db.q("SELECT d.*, (SELECT COUNT(*) FROM draft_files f WHERE f.draft_id=d.id) files FROM drafts d "
                         "WHERE d.user_id=? AND d.sending IS NULL ORDER BY d.updated DESC LIMIT 200", (user_id,))
        return [{"id": r["id"], "account_id": r["account_id"], "to": r["rcpt_to"] or "", "subject": r["subject"] or "",
                 "snippet": mime.snippet(self.text(r)[0]), "mode": r["mode"], "updated": r["updated"],
                 "files": r["files"], "error": r["error"]} for r in rows]

    @staticmethod
    def text(r) -> tuple[str, bool, bool]:
        """(what was typed, as plain text; whether a signature follows; whether it has formatting a phone would lose)."""
        html = r["html"] or ""
        m = _SIG.search(html)
        typed = html[:m.start()] if m else html
        rest = re.sub(r"</?(?:br|div|p|span)\b[^>]*>", "", typed, flags=re.I)
        return mime.html_to_text(typed), bool(m), bool(re.search(r"<[a-z]", rest, re.I))

    def get(self, user_id: int, did: int) -> dict:
        r = self._own(user_id, did)
        text, signed, formatted = self.text(r)
        files = self.db.q("SELECT id, name, type, size FROM draft_files WHERE draft_id=? ORDER BY id", (did,))
        return {"id": r["id"], "account_id": r["account_id"], "to": r["rcpt_to"] or "", "cc": r["cc"] or "",
                "bcc": r["bcc"] or "", "subject": r["subject"] or "", "html": r["html"] or "", "quote": r["quote"] or "",
                "text": text, "signed": signed, "formatted": formatted, "mode": r["mode"], "source_id": r["source_id"],
                "include_attachments": bool(r["include_attachments"]), "rev": r["rev"], "updated": r["updated"],
                "error": r["error"], "files": [dict(f) for f in files]}

    def save(self, user_id: int, b: dict, sending: bool = False) -> dict:
        """Creates or updates a draft; {id, rev}. Raises Conflict if it was saved from elsewhere since `rev`."""
        acct = self.db.one("SELECT id FROM accounts WHERE id=? AND user_id=?", (int(b.get("account_id") or 0), user_id))
        mode = b.get("mode") if b.get("mode") in MODES else "new"
        source = self.db.one("SELECT m.id FROM messages m JOIN accounts a ON a.id=m.account_id WHERE m.id=? AND "
                             "a.user_id=?", (int(b.get("source_id") or 0), user_id))
        vals = (acct["id"] if acct else None, str(b.get("to") or "")[:20000], str(b.get("cc") or "")[:20000],
                str(b.get("bcc") or "")[:20000], str(b.get("subject") or "")[:2000], str(b.get("html") or ""),
                str(b.get("quote") or ""), mode, source["id"] if source else None,
                int(bool(b.get("include_attachments", True))), time.time())
        with self.db.lock:
            did = int(b.get("id") or 0)
            if did:
                r = self._own(user_id, did)
                if r["sending"] or (not sending and b.get("rev") and int(b["rev"]) != r["rev"]):
                    raise Conflict("this draft was changed or sent on another device")
                self.db.x("UPDATE drafts SET account_id=?, rcpt_to=?, cc=?, bcc=?, subject=?, html=?, quote=?, mode=?, "
                          "source_id=?, include_attachments=?, updated=?, rev=rev+1, error=NULL WHERE id=?", (*vals, did))
            else:
                did = self.db.x("INSERT INTO drafts(account_id, rcpt_to, cc, bcc, subject, html, quote, mode, source_id, "
                                "include_attachments, updated, user_id, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (*vals, user_id, time.time()))
            rev = self.db.one("SELECT rev FROM drafts WHERE id=?", (did,))["rev"]
        if not sending:
            self._tell(user_id)
        return {"id": did, "rev": rev}

    def delete(self, user_id: int, did: int) -> None:
        if self._own(user_id, did)["sending"]:
            raise Conflict("this draft is being sent")
        self.db.x("DELETE FROM drafts WHERE id=?", (did,))
        self._tell(user_id)

    # ------------------------------------------------------------------ files
    def add_file(self, user_id: int, did: int, name: str, ctype: str, data: str) -> dict:
        self._own(user_id, did)
        raw = base64.b64decode(data)
        used = self.db.one("SELECT COALESCE(SUM(size),0) n FROM draft_files WHERE draft_id=?", (did,))["n"]
        if used + len(raw) > MAX_FILES:
            raise ValueError("attachments can be 40 MB in all")
        fid = self.db.x("INSERT INTO draft_files(draft_id, name, type, size, data) VALUES(?,?,?,?,?)",
                        (did, str(name or "file")[:300], str(ctype or "application/octet-stream")[:200], len(raw), raw))
        return {"id": fid, "size": len(raw)}

    def file(self, user_id: int, did: int, fid: int):
        self._own(user_id, did)
        r = self.db.one("SELECT name, type, data FROM draft_files WHERE id=? AND draft_id=?", (fid, did))
        if r is None:
            raise KeyError("file not found")
        return r

    def drop_file(self, user_id: int, did: int, fid: int) -> None:
        self._own(user_id, did)
        self.db.x("DELETE FROM draft_files WHERE id=? AND draft_id=?", (fid, did))

    def set_files(self, did: int, files: list[dict]) -> None:
        """Exactly these files ({name, type, data in base64}): what a sent mail carried, for Undo."""
        rows = [(did, str(f["name"])[:300], str(f.get("type") or "application/octet-stream")[:200],
                 base64.b64decode(f["data"])) for f in files]
        with self.db.tx() as cx:
            cx.execute("DELETE FROM draft_files WHERE draft_id=?", (did,))
            cx.executemany("INSERT INTO draft_files(draft_id, name, type, data, size) VALUES(?,?,?,?,?)",
                           [(*r, len(r[3])) for r in rows])

    # ------------------------------------------------------------------ while a mail waits to go out (schedule.py)
    def hold(self, user_id: int, did: int, sid: int) -> None:
        self.db.x("UPDATE drafts SET sending=? WHERE id=?", (sid, did))
        self._tell(user_id)

    def back(self, user_id: int, sid: int, error: str | None = None) -> int | None:
        """The send was undone, or failed: its draft is a draft again."""
        r = self.db.one("SELECT id FROM drafts WHERE sending=? AND user_id=?", (sid, user_id))
        if r is None:
            return None
        self.db.x("UPDATE drafts SET sending=NULL, error=?, updated=?, rev=rev+1 WHERE id=?", (error, time.time(), r["id"]))
        self._tell(user_id)
        return r["id"]

    def gone(self, sid: int) -> None:
        self.db.x("DELETE FROM drafts WHERE sending=?", (sid,))
