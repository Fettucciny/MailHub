"""Screening: one list of MailHub's recent automatic decisions, for the user to keep or revert (the iPhone tab).

Three kinds, newest first:
- `spam`: a mail the filter moved (rescued from Junk, or moved to Junk); revert = Undo (moves it back, learns).
- `calendar`: an event the calendar agent added from a mail; revert = "Not relevant" (removed, learned).
- `trial`: during the spam trial, a mail where MailHub's verdict differs from the provider's; keep = "MailHub
  is right", revert = "the provider is right" (the trial's own feedback).

"Keep" is remembered in `screening_reviewed` (spam, calendar) or the trial's feedback; kept and reverted items
stay in the list (so a mistaken swipe can be seen and undone) but count as done.
"""
from __future__ import annotations

import time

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
        out = []
        for r in self.db.q("SELECT * FROM spam_log WHERE user_id=? AND ts>? ORDER BY ts DESC LIMIT 200", (user_id, since)):
            key = f"spam:{r['id']}"
            rescue = r["action"] == "rescue"
            out.append({
                "key": key, "kind": "spam", "action": r["action"], "when": r["ts"],
                "title": r["subject"] or "(no subject)", "from": r["from_addr"] or "",
                "summary": "Rescued from Junk" if rescue else "Moved to Junk",
                "reason": r["reason"] or "", "message_id": r["message_id"],
                "state": "reverted" if r["undone"] else ("kept" if reviewed.get(key) == "keep" else "open"),
                "keep_label": "Keep", "revert_label": "Put back in Junk" if rescue else "Not spam",
                "can_reopen": not r["undone"]})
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
        trial = self.app.spam.trial_summary(user_id, "disagree", 200)
        for v in trial["items"]:
            if (v["date"] or 0) < since:
                continue
            key = f"trial:{v['account_id']}:{v['msgid']}"
            fb = v["feedback"]
            out.append({
                "key": key, "kind": "trial", "action": v["verdict"], "when": v["date"],
                "title": v["subject"] or "(no subject)", "from": v["from"] or "",
                "summary": f"MailHub says {v['verdict']}, {v['provider_name']} says {v['provider']}",
                "reason": v["reason"] or "", "message_id": v["message_id"],
                "state": "kept" if fb == "mailhub" else "reverted" if fb == "provider" else "open",
                "keep_label": "MailHub is right", "revert_label": f"{v['provider_name']} is right", "can_reopen": True})
        out.sort(key=lambda x: x["when"] or 0, reverse=True)
        return {"items": out, "open": sum(1 for x in out if x["state"] == "open")}

    def keep(self, user_id: int, key: str) -> None:
        kind, _, ref = key.partition(":")
        if kind == "trial":
            aid, _, msgid = ref.partition(":")
            if not self.app.spam.trial_feedback(user_id, int(aid), msgid, "mailhub"):
                raise KeyError("not found")
            return
        self._own(user_id, kind, ref)
        self.db.x("INSERT OR REPLACE INTO screening_reviewed(user_id, key, action, ts) VALUES(?,?,?,?)",
                  (user_id, key, "keep", time.time()))

    def reopen(self, user_id: int, key: str) -> None:
        """Undo a swipe: a kept item becomes open again; a reverted calendar event goes back in the calendar."""
        kind, _, ref = key.partition(":")
        if kind == "trial":
            aid, _, msgid = ref.partition(":")
            self.app.spam.trial_feedback(user_id, int(aid), msgid, None)
            return
        if kind == "cal":
            e = self.db.one("SELECT status FROM cal_events WHERE id=? AND user_id=?", (int(ref), user_id))
            if e is not None and e["status"] == "irrelevant":
                self.app.calendar.mark_relevant(user_id, int(ref))
        self.db.x("DELETE FROM screening_reviewed WHERE user_id=? AND key=?", (user_id, key))

    def _own(self, user_id: int, kind: str, ref: str) -> None:
        table = {"spam": "spam_log", "cal": "cal_events"}.get(kind)
        if table is None or not ref.isdigit() or not self.db.one(
                f"SELECT 1 FROM {table} WHERE id=? AND user_id=?", (int(ref), user_id)):
            raise KeyError("not found")
