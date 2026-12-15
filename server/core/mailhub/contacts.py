"""Address suggestions while typing To/Cc/Bcc (the user asked 2026-12-15 for "type a name, get the address").

Illinois' directory can't be searched from the server (LDAP only on campus, the web directory behind a reCAPTCHA,
Microsoft Graph waits on the university's approval), so names come from the user's own mail: people they wrote to
count most, then people who wrote to them (not from Junk or Trash, no no-reply senders).
"""
from __future__ import annotations

import json
import re
import threading
import time

REFRESH_S = 600  # rebuilt after this long, or after a minute when new mail has come in since
NEW_MAIL_S = 60
NOREPLY = re.compile(r"(^|[._-])(no-?reply|do-?not-?reply|donotreply|mailer-daemon|bounce|notifications?)([._+-]|@)", re.I)


class Contacts:
    def __init__(self, db):
        self.db = db
        self._cache: dict[int, tuple[float, int, list[dict]]] = {}
        self._lock = threading.Lock()

    def _build(self, user_id: int) -> list[dict]:
        own = {r["email"].lower() for r in self.db.q("SELECT email FROM accounts WHERE user_id=?", (user_id,))}
        people: dict[str, dict] = {}

        def add(name, addr, w, date, sent):
            addr = (addr or "").strip().lower()
            if not addr or "@" not in addr or addr in own:
                return
            p = people.setdefault(addr, {"email": addr, "name": "", "score": 0.0, "last": 0.0, "wrote": 0})
            name = (name or "").strip().strip('"')
            if name and name.lower() != addr and (sent or not p["name"]):
                p["name"] = name
            p["score"] += w
            p["last"] = max(p["last"], date or 0)
            p["wrote"] += 1 if sent else 0

        for r in self.db.q(
                "SELECT m.to_json, m.cc_json, m.date FROM messages m JOIN folders f ON f.id=m.folder_id "
                "JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND f.special='sent'", (user_id,)):
            for col in ("to_json", "cc_json"):
                try:
                    for x in json.loads(r[col] or "[]"):
                        add(x.get("name"), x.get("email"), 5.0, r["date"], True)
                except (ValueError, AttributeError):
                    pass
        for r in self.db.q(
                "SELECT m.from_name, m.from_addr, max(m.date) AS date, count(*) AS n FROM messages m "
                "JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id "
                "WHERE a.user_id=? AND (f.special IS NULL OR f.special NOT IN ('junk','trash','sent','drafts')) "
                "GROUP BY m.from_addr", (user_id,)):
            if r["from_addr"] and not NOREPLY.search(r["from_addr"]):
                add(r["from_name"], r["from_addr"], min(r["n"], 20) * 0.5, r["date"], False)
        out = list(people.values())
        for p in out:
            p["words"] = [w for w in re.split(r"[\s,.'\"()<>@_-]+", (p["name"] + " " + p["email"]).lower()) if w]
        return out

    def people(self, user_id: int) -> list[dict]:
        top = (self.db.one("SELECT max(id) AS n FROM messages") or {"n": 0})["n"] or 0
        with self._lock:
            hit = self._cache.get(user_id)
        if hit:
            age = time.time() - hit[0]
            if age < (REFRESH_S if top == hit[1] else NEW_MAIL_S):
                return hit[2]
        out = self._build(user_id)
        with self._lock:
            self._cache[user_id] = (time.time(), top, out)
        return out

    def search(self, user_id: int, q: str, limit: int = 8) -> list[dict]:
        terms = [t for t in re.split(r"[\s,]+", q.lower().strip()) if t]
        if not terms:
            return []
        now = time.time()
        hits = []
        for p in self.people(user_id):
            if all(any(w.startswith(t) for w in p["words"]) or p["email"].startswith(t) for t in terms):
                recency = 1.0 / (1 + max(0.0, now - p["last"]) / (90 * 86400))
                hits.append((p["score"] * (0.5 + recency) + (50 if p["wrote"] else 0), p))
        hits.sort(key=lambda x: -x[0])
        return [{"name": p["name"], "email": p["email"], "wrote": p["wrote"]} for _, p in hits[:limit]]
