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
UNDO_MAX_S = 30      # undo send: how long a mail may wait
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
            if "undo" not in {r[1] for r in self.db.conn.execute("PRAGMA table_info(scheduled)")}:
                self.db.conn.execute("ALTER TABLE scheduled ADD COLUMN undo INTEGER NOT NULL DEFAULT 0")
        self._wake = threading.Event()
        # the server stopped in the middle of a send: nobody knows if it went out, so say so and send nothing
        for r in self.db.q("SELECT id, user_id, undo FROM scheduled WHERE status='sending'"):
            why = "MailHub restarted while sending this. Check Sent before you send it again."
            self.db.x("UPDATE scheduled SET status=?, error=? WHERE id=?", ("cancelled" if r["undo"] else "failed", why, r["id"]))
            if r["undo"]:
                self.app.drafts.back(r["user_id"], r["id"], why)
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
    def add(self, user_id: int, account_id: int, msg: EmailMessage, reply_to_id: int | None, send_at: float,
            undo: bool = False) -> int:
        rcpt = ", ".join(x for x in (msg.get("To"), msg.get("Cc")) if x)
        sid = self.db.x("INSERT INTO scheduled(user_id, account_id, send_at, raw, reply_to_id, subject, rcpt, created, undo) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (user_id, account_id, send_at, msg.as_bytes(), reply_to_id,
                                                    str(msg.get("Subject") or ""), rcpt, time.time(), int(undo)))
        if undo:
            return sid   # goes out when its draft is attached to it: start()
        log.info("send later: %s for user %s at %s", sid, user_id, time.strftime("%Y-%m-%d %H:%M", time.localtime(send_at)))
        return sid

    def start(self) -> None:
        """A mail with an undo time was added: look at its time now, not at the next round."""
        self._wake.set()

    def undo(self, user_id: int, sid: int) -> int | None:
        """Undo send: the id of the draft it became again, or None if it is too late."""
        if not self.db.x("UPDATE scheduled SET status='cancelled', raw=x'' WHERE id=? AND user_id=? AND undo=1 AND "
                         "status='waiting'", (sid, user_id)):
            return None
        return self.app.drafts.back(user_id, sid)

    def list(self, user_id: int) -> list[dict]:
        return [dict(r) for r in self.db.q(
            "SELECT id, account_id, send_at, subject, rcpt, status, error, created, sent FROM scheduled WHERE user_id=? "
            "AND undo=0 AND (status IN ('waiting','sending','failed') OR sent > ?) ORDER BY send_at", (user_id, time.time() - 86400))]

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
            nxt = self.db.one("SELECT MIN(send_at) t FROM scheduled WHERE status='waiting' AND send_at>?", (time.time(),))["t"]
            self._wake.wait(max(0.05, min(CHECK_EVERY_S, (nxt - time.time()) if nxt else CHECK_EVERY_S)))
            self._wake.clear()

    def send_due(self) -> None:
        for r in self.db.q("SELECT * FROM scheduled WHERE status='waiting' AND send_at<=? ORDER BY send_at", (time.time(),)):
            if self.app.workers.get(r["account_id"]) is None:
                continue  # account not running: try again next round
            if self.db.x("UPDATE scheduled SET status='sending' WHERE id=? AND status='waiting'", (r["id"],)) == 0:
                continue
            # each on its own thread: a slow account must not hold back another's mail
            threading.Thread(target=self._send, args=(r,), name=f"send-{r['id']}", daemon=True).start()

    def _send(self, r) -> None:
        msg = email.message_from_bytes(r["raw"], _class=EmailMessage, policy=default_policy)
        del msg["Date"]
        msg["Date"] = email.utils.formatdate(localtime=True)
        kind = "sent" if r["undo"] else "scheduled"
        try:
            w = self.app.workers.get(r["account_id"])
            if w is None:
                raise RuntimeError("the mail account isn't connected right now")
            w.call(w.send, msg, r["reply_to_id"]).result(timeout=300)
        except Exception as e:  # noqa: BLE001
            acct = self.db.one("SELECT * FROM accounts WHERE id=?", (r["account_id"],))
            why = ((send_error(e, acct) if acct else str(e)) or type(e).__name__)[:300]
            # not retried by itself: a send that timed out may have gone out (the user can send it again)
            self.db.x("UPDATE scheduled SET status=?, error=? WHERE id=?", ("cancelled" if r["undo"] else "failed", why, r["id"]))
            log.warning("send %s failed: %s", r["id"], e)
            draft = self.app.drafts.back(r["user_id"], r["id"], why) if r["undo"] else None
            self.app.hub.publish(r["user_id"], {"type": kind, "id": r["id"], "status": "failed", "draft": draft,
                                                "subject": r["subject"], "error": why[:200]})
            return
        self.db.x("UPDATE scheduled SET status='sent', sent=?, raw=x'' WHERE id=?", (time.time(), r["id"]))
        self.app.drafts.gone(r["id"])
        log.info("mail %s sent from account %s", r["id"], r["account_id"])
        self.app.hub.publish(r["user_id"], {"type": kind, "id": r["id"], "status": "sent", "subject": r["subject"]})
