"""Screening: the review panel. Mail for the user to score, and the calendar agent's additions to keep or revert.

Two kinds, newest first:
- `mail`: a mail the spam filter moved (to Junk or back to the Inbox), any mail the phishing check flags
  (risk.py), and, during the spam trial, mail where MailHub and the provider disagree. The user scores it as real
  mail (blue) or junk (purple) and that choice is the ground truth (asked 2026-12-16): the mail goes there, the
  sender is labelled for the model, and MailHub never moves it back. The card shows only where the mail is now,
  not who moved it.
- `calendar`: an event the calendar agent added from a mail; revert = "Not relevant" (removed, learned).

A choice is remembered in `screening_reviewed` (mail: "real" or "junk"; calendar: "keep"); scored and reverted
items stay in the list (so a mistaken swipe can be seen and changed) but count as done.
"""
from __future__ import annotations

import time

from . import risk

WINDOW_S = 14 * 86400


class Screening:
    def __init__(self, app):
        self.app = app
        self.db = app.db

    def _reviewed(self, user_id: int) -> dict[str, str]:
        return {r["key"]: r["action"] for r in self.db.q(
            "SELECT key, action FROM screening_reviewed WHERE user_id=? AND ts>?", (user_id, time.time() - 2 * WINDOW_S))}

    def items(self, user_id: int, days: float = 14) -> dict:
        since = time.time() - min(days, 60) * 86400
        reviewed = self._reviewed(user_id)
        out = self._mail(user_id, since, reviewed)
        for r in self.db.q("SELECT e.*, m.subject msg_subject, m.from_addr FROM cal_events e LEFT JOIN messages m "
                           "ON m.id=e.message_id WHERE e.user_id=? AND e.created>? AND e.status IN "
                           "('added','irrelevant','removed','updated') ORDER BY e.created DESC LIMIT 200",
                           (user_id, since)):
            key = f"cal:{r['id']}"
            state = ("reverted" if r["status"] in ("irrelevant", "removed")
                     else "kept" if reviewed.get(key) == "keep" else "open")
            out.append({
                "key": key, "kind": "calendar", "action": r["source"], "when": r["created"],
                "title": r["title"] or "(event)", "from": r["from_addr"] or "",
                "summary": {"invite": "Invitation added to your calendar", "reservation": "Reservation added to your calendar",
                            "read": "Event read from a mail and added"}.get(r["source"], "Added to your calendar"),
                "reason": r["msg_subject"] or "", "message_id": r["message_id"], "start": r["start"],
                "all_day": bool(r["all_day"]), "state": state, "keep_label": "Keep",
                "revert_label": "Not relevant", "can_reopen": r["status"] in ("added", "updated", "irrelevant")})
        out.sort(key=lambda x: x["when"] or 0, reverse=True)
        return {"items": out, "open": sum(1 for x in out if x["state"] == "open")}

    # ------------------------------------------------------------------ mail to score
    def _mail(self, user_id: int, since: float, reviewed: dict[str, str]) -> list[dict]:
        found: dict[tuple[int, str], float] = {}   # (account, Message-ID) -> when

        def add(aid, msgid, when):
            if aid and msgid:
                found[(aid, msgid)] = max(found.get((aid, msgid), 0), when or 0)

        for r in self.db.q("SELECT account_id, msgid, message_id, ts FROM spam_log WHERE user_id=? AND ts>?",
                           (user_id, since)):
            add(r["account_id"], r["msgid"] or f"<row-{r['message_id']}@mailhub>", r["ts"])
        for r in self.db.q("SELECT m.id, m.account_id, m.msgid, m.date FROM messages m JOIN folders f ON "
                           "f.id=m.folder_id JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND m.risk>=? "
                           "AND m.date>? AND f.special IN ('inbox','junk')", (user_id, risk.SUSPICIOUS, since)):
            add(r["account_id"], r["msgid"] or f"<row-{r['id']}@mailhub>", r["date"])
        user = self.db.one("SELECT spam_mode FROM users WHERE id=?", (user_id,))
        if user and user["spam_mode"] == "trial":
            for v in self.db.q("SELECT account_id, msgid, date FROM verdicts WHERE user_id=? AND date>? AND "
                               "verdict IN ('inbox','junk') AND verdict!=provider", (user_id, since)):
                add(v["account_id"], v["msgid"], v["date"])
        for key, choice in reviewed.items():   # scored mail stays listed (under "All") while it's in the window
            if key.startswith("mail:") and choice in ("real", "junk"):
                aid, _, msgid = key[5:].partition(":")
                if aid.isdigit():
                    found.setdefault((int(aid), msgid), 0)
        out = []
        for (aid, msgid), when in found.items():
            r = self._row(user_id, aid, msgid)
            if r is None or r["special"] not in ("inbox", "junk"):
                continue   # deleted, archived or in Trash: nothing to score
            key = f"mail:{aid}:{msgid}"
            choice = reviewed.get(key)
            choice = choice if choice in ("real", "junk") else None
            when = when or r["date"]
            if when < since:
                continue
            out.append({
                "key": key, "kind": "mail", "action": r["special"], "place": r["special"], "choice": choice,
                "when": when, "title": r["subject"] or "(no subject)", "from": r["from_addr"] or "",
                "summary": "", "reason": "", "message_id": r["id"], "start": None,
                "state": "done" if choice else "open", "keep_label": "Real mail", "revert_label": "Junk",
                "can_reopen": True})
        return out

    def _row(self, user_id: int, aid: int, msgid: str):
        q = ("SELECT m.*, f.special FROM messages m JOIN folders f ON f.id=m.folder_id JOIN accounts a ON "
             "a.id=m.account_id WHERE a.user_id=? AND m.account_id=? AND ")
        if msgid.startswith("<row-") and msgid.endswith("@mailhub>") and msgid[5:-9].isdigit():
            return self.db.one(q + "m.id=?", (user_id, aid, int(msgid[5:-9])))
        # mail to yourself has a Sent copy with the same Message-ID: the Inbox or Junk copy is the one to score
        return self.db.one(q + "m.msgid=? ORDER BY f.special IN ('inbox','junk') DESC, m.id DESC LIMIT 1",
                           (user_id, aid, msgid))

    def choose(self, user_id: int, key: str, choice: str) -> None:
        """The user's score for a mail: it goes to the Inbox (real) or Junk, the sender is labelled for the model,
        and MailHub's own opposite move counts as undone, so it never moves the mail back."""
        kind, _, ref = key.partition(":")
        aid, _, msgid = ref.partition(":")
        if kind != "mail" or not aid.isdigit() or choice not in ("real", "junk"):
            raise KeyError("not found")
        aid = int(aid)
        r = self._row(user_id, aid, msgid)
        if r is None:
            raise KeyError("not found")
        target = "inbox" if choice == "real" else "junk"
        if r["special"] != target:
            w = self.app.workers.get(aid)
            if w is None:
                raise RuntimeError("that mail account isn't connected right now")
            w.call(w.to_special, [r["id"]], target).result(timeout=180)
        spam = self.app.spam
        spam.label(user_id, [r["id"]], choice == "junk")
        self.db.x("UPDATE spam_log SET undone=1 WHERE user_id=? AND account_id=? AND msgid=? AND action=?",
                  (user_id, aid, r["msgid"], "junk" if choice == "real" else "rescue"))
        v = self.db.one("SELECT verdict FROM verdicts WHERE account_id=? AND msgid=?", (aid, msgid))
        if v and v["verdict"] in ("inbox", "junk"):
            spam.trial_feedback(user_id, aid, msgid, "mailhub" if v["verdict"] == target else "provider")
        self.db.x("INSERT OR REPLACE INTO screening_reviewed(user_id, key, action, ts) VALUES(?,?,?,?)",
                  (user_id, key, choice, time.time()))

    # ------------------------------------------------------------------ calendar
    def keep(self, user_id: int, key: str) -> None:
        kind, _, ref = key.partition(":")
        if kind == "mail":
            return self.choose(user_id, key, "real")   # older apps: swipe right
        self._own(user_id, kind, ref)
        self.db.x("INSERT OR REPLACE INTO screening_reviewed(user_id, key, action, ts) VALUES(?,?,?,?)",
                  (user_id, key, "keep", time.time()))

    def reopen(self, user_id: int, key: str) -> None:
        """Undo a swipe: a kept item becomes open again; a reverted calendar event goes back in the calendar."""
        kind, _, ref = key.partition(":")
        if kind == "cal":
            e = self.db.one("SELECT status FROM cal_events WHERE id=? AND user_id=?", (int(ref), user_id))
            if e is not None and e["status"] == "irrelevant":
                self.app.calendar.mark_relevant(user_id, int(ref))
        self.db.x("DELETE FROM screening_reviewed WHERE user_id=? AND key=?", (user_id, key))

    def _own(self, user_id: int, kind: str, ref: str) -> None:
        table = {"cal": "cal_events"}.get(kind)
        if table is None or not ref.isdigit() or not self.db.one(
                f"SELECT 1 FROM {table} WHERE id=? AND user_id=?", (int(ref), user_id)):
            raise KeyError("not found")
