"""Send later (the user asked 2026-12-15): a mail is built when the user clicks Send later, kept in `scheduled`
and sent by the account's worker when its time comes (the Date header is set then).

`suggest()` proposes 8:00 on the recipient's next business day, in the recipient's time zone. Mail has no time zone
of a person, so it is the UTC offset in the Date header of the newest mail that person sent the user (cached bodies:
the last 30 days, then the cached .eml of older mail if any). That offset is the sender's clock when they wrote, so
a daylight-saving change between then and the send date can make it an hour off. With no mail from them, the user's
own time zone (the browser's) is used, and the UI says which it was.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import logging
import os
import threading
import time
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.policy import default as default_policy

from . import mime
from .limits import send_error

log = logging.getLogger("mailhub.schedule")

CHECK_EVERY_S = 20
SEND_HOUR = 8
SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduled (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, account_id INTEGER NOT NULL, send_at REAL NOT NULL,
  raw BLOB NOT NULL, reply_to_id INTEGER, subject TEXT, rcpt TEXT, status TEXT NOT NULL DEFAULT 'waiting',
  error TEXT, created REAL, sent REAL);
CREATE INDEX IF NOT EXISTS scheduled_due ON scheduled(status, send_at);
"""


def next_business_day_8am(now_utc: float, offset_min: int) -> float:
    """8:00 on the next business day (Mon-Fri, not today) at a fixed UTC offset; a unix time."""
    tz = dt.timezone(dt.timedelta(minutes=offset_min))
    day = dt.datetime.fromtimestamp(now_utc, tz).date() + dt.timedelta(days=1)
    while day.weekday() >= 5:
        day += dt.timedelta(days=1)
    return dt.datetime(day.year, day.month, day.day, SEND_HOUR, 0, tzinfo=tz).timestamp()


class Scheduler:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        with self.db.lock:
            self.db.conn.executescript(SCHEMA)
        threading.Thread(target=self._loop, name="send-later", daemon=True).start()

    # ------------------------------------------------------------------ suggestion
    def sender_offset(self, user_id: int, addr: str) -> tuple[int, float] | None:
        """(UTC offset in minutes, date) from the Date header of the newest cached mail this address sent the user."""
        rows = self.db.q(
            "SELECT m.id, m.account_id, m.date FROM messages m JOIN accounts a ON a.id=m.account_id "
            "WHERE a.user_id=? AND m.from_addr=? AND m.body_cached=1 ORDER BY m.date DESC LIMIT 5",
            (user_id, addr.lower()))
        for r in rows:
            path = self.app.cache_path(r["account_id"], r["id"])
            if not os.path.exists(path):
                continue
            with open(path, "rb") as fh:
                head = fh.read(64 * 1024)
            date = BytesHeaderParser(policy=default_policy).parsebytes(head).get("Date")
            parsed = email.utils.parsedate_tz(str(date or ""))
            if parsed and parsed[9] is not None:
                return int(parsed[9] // 60), r["date"]
        return None

    def suggest(self, user_id: int, to: str, own_offset_min: int) -> dict:
        people = mime.addresses(to or "")
        who = people[0] if people else None
        found = self.sender_offset(user_id, who["email"]) if who else None
        offset = found[0] if found else own_offset_min
        at = next_business_day_8am(time.time(), offset)
        return {"send_at": at, "offset_min": offset, "basis": "theirs" if found else "yours",
                "who": (who["name"] or who["email"]) if who else None, "seen": found[1] if found else None}

    # ------------------------------------------------------------------ queue
    def add(self, user_id: int, account_id: int, msg: EmailMessage, reply_to_id: int | None, send_at: float) -> int:
        rcpt = ", ".join(x for x in (msg.get("To"), msg.get("Cc")) if x)
        sid = self.db.x("INSERT INTO scheduled(user_id, account_id, send_at, raw, reply_to_id, subject, rcpt, created) "
                        "VALUES(?,?,?,?,?,?,?,?)", (user_id, account_id, send_at, msg.as_bytes(), reply_to_id,
                                                    str(msg.get("Subject") or ""), rcpt, time.time()))
        log.info("send later: %s for user %s at %s", sid, user_id, time.strftime("%Y-%m-%d %H:%M", time.localtime(send_at)))
        return sid

    def list(self, user_id: int) -> list[dict]:
        return [dict(r) for r in self.db.q(
            "SELECT id, account_id, send_at, subject, rcpt, status, error, created, sent FROM scheduled WHERE user_id=? "
            "AND (status IN ('waiting','sending','failed') OR sent > ?) ORDER BY send_at", (user_id, time.time() - 86400))]

    def cancel(self, user_id: int, sid: int) -> bool:
        return self.db.x("UPDATE scheduled SET status='cancelled' WHERE id=? AND user_id=? AND status IN ('waiting','failed')",
                         (sid, user_id)) > 0

    def retry(self, user_id: int, sid: int) -> bool:
        """A failed (or waiting) one: send it in the next round."""
        return self.db.x("UPDATE scheduled SET status='waiting', send_at=?, error=NULL WHERE id=? AND user_id=? "
                         "AND status IN ('waiting','failed')", (time.time(), sid, user_id)) > 0

    def _loop(self) -> None:
        time.sleep(15)
        while True:
            try:
                self.send_due()
            except Exception:  # noqa: BLE001
                log.exception("send later failed")
            time.sleep(CHECK_EVERY_S)

    def send_due(self) -> int:
        sent = 0
        for r in self.db.q("SELECT * FROM scheduled WHERE status='waiting' AND send_at<=? ORDER BY send_at", (time.time(),)):
            w = self.app.workers.get(r["account_id"])
            if w is None:
                continue  # account not running: try again next round
            if self.db.x("UPDATE scheduled SET status='sending' WHERE id=? AND status='waiting'", (r["id"],)) == 0:
                continue
            msg = email.message_from_bytes(r["raw"], _class=EmailMessage, policy=default_policy)
            del msg["Date"]
            msg["Date"] = email.utils.formatdate(localtime=True)
            try:
                w.call(w.send, msg, r["reply_to_id"]).result(timeout=300)
            except Exception as e:  # noqa: BLE001
                acct = self.db.one("SELECT * FROM accounts WHERE id=?", (r["account_id"],))
                why = (send_error(e, acct) if acct else str(e))[:300]
                # not retried by itself: a send that timed out may have gone out (the user can send it again)
                self.db.x("UPDATE scheduled SET status='failed', error=? WHERE id=?", (why, r["id"]))
                log.warning("send later %s failed: %s", r["id"], e)
                self.app.hub.publish(r["user_id"], {"type": "scheduled", "id": r["id"], "status": "failed",
                                                    "subject": r["subject"], "error": why[:200]})
                continue
            self.db.x("UPDATE scheduled SET status='sent', sent=?, raw=x'' WHERE id=?", (time.time(), r["id"]))
            log.info("send later %s sent", r["id"])
            self.app.hub.publish(r["user_id"], {"type": "scheduled", "id": r["id"], "status": "sent", "subject": r["subject"]})
            sent += 1
        return sent
