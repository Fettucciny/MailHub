"""Push notifications to the iPhone app through Apple (APNs).

Private by design: a push carries only "New mail", the badge and message ids. The app's Notification
Service Extension asks this server for the sender and subject (`GET /api/push/summary`) before iOS shows it,
so neither passes through Apple. If it can't reach the server (away from home without the public hostname),
the phone shows "New mail".

Token auth: the team's APNs key (`.p8`, the same one DeskWidget's relay uses, mounted read-only) signs a JWT
that Apple accepts for an hour; HTTP/2 through httpx. One sender thread. Tokens Apple calls gone are dropped.

The badge follows the user's unread inbox count: besides new-mail pushes, a badge-only push goes out (at most
every BADGE_GAP_S) when the count changes, e.g. after reading mail on the PC.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import threading
import time
from pathlib import Path

log = logging.getLogger("mailhub.push")

HOSTS = {"production": "https://api.push.apple.com", "development": "https://api.sandbox.push.apple.com"}
TOKEN_LIFETIME_S = 50 * 60
GONE_REASONS = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic", "ExpiredToken"}
BADGE_GAP_S = 20.0


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Apns:
    def __init__(self, key_path: str = "", key_id: str = "", team_id: str = "", topic: str = "",
                 memory: bool = False):
        self.key_path, self.key_id, self.team_id, self.topic = key_path, key_id, team_id, topic
        self.memory = memory            # tests: record instead of sending
        self.sent: list[dict] = []
        self._jwt: tuple[float, str] | None = None
        self._client = None

    @property
    def enabled(self) -> bool:
        return self.memory or bool(self.key_path and self.key_id and self.team_id and self.topic
                                   and Path(self.key_path).is_file())

    def _token(self) -> str:
        if self._jwt and time.time() - self._jwt[0] < TOKEN_LIFETIME_S:
            return self._jwt[1]
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        key = serialization.load_pem_private_key(Path(self.key_path).read_bytes(), password=None)
        now = time.time()
        signing_input = (_b64(json.dumps({"alg": "ES256", "kid": self.key_id}).encode()) + "." +
                         _b64(json.dumps({"iss": self.team_id, "iat": int(now)}).encode()))
        r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
        self._jwt = (now, f"{signing_input}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}")
        return self._jwt[1]

    def send(self, token: str, environment: str, payload: dict, priority: int = 10,
             collapse_id: str | None = None) -> str:
        """'ok', 'gone' (token no longer valid) or 'error'."""
        if self.memory:
            self.sent.append({"token": token, "environment": environment, "payload": payload,
                              "priority": priority, "collapse_id": collapse_id})
            return "gone" if token.startswith("dead") else "ok"  # tests: a "dead…" token is one Apple calls gone
        import httpx

        if self._client is None:
            self._client = httpx.Client(http2=True, timeout=15)
        headers = {"authorization": f"bearer {self._token()}", "apns-topic": self.topic,
                   "apns-push-type": "alert", "apns-priority": str(priority)}
        if collapse_id:
            headers["apns-collapse-id"] = collapse_id
        host = HOSTS.get(environment, HOSTS["production"])
        resp = self._client.post(f"{host}/3/device/{token}", headers=headers,
                                 content=json.dumps(payload, separators=(",", ":")).encode())
        if resp.status_code == 200:
            return "ok"
        try:
            reason = (resp.json() if resp.content else {}).get("reason", "")
        except ValueError:
            reason = ""
        if resp.status_code == 410 or reason in GONE_REASONS:
            return "gone"
        log.warning("push refused: %s %s", resp.status_code, reason)
        return "error"


RECENT_S = 3600   # how long a new-mail push can still be replaced when its mail moves to Junk


class Pusher:
    """Watches the hub's events; sends new-mail and badge pushes to each user's registered iPhones."""

    def __init__(self, db, apns: Apns | None = None, urgency=None):
        self.db = db
        self.urgency = urgency  # Urgency (urgency.py): which new mails get a time-sensitive push
        if apns is None and os.environ.get("MAILHUB_APNS_MEMORY") == "1":
            apns = Apns(topic="test", memory=True)  # the TEST instance: record pushes (GET /api/push/test-sent)
        self.apns = apns or Apns(os.environ.get("MAILHUB_APNS_KEY_PATH", "/apns/apns.p8"),
                                 os.environ.get("MAILHUB_APNS_KEY_ID", ""),
                                 os.environ.get("MAILHUB_APNS_TEAM_ID", ""),
                                 os.environ.get("MAILHUB_APNS_TOPIC", "com.fettucciny.mailhub"))
        self._queue: queue.Queue = queue.Queue()
        self._badge_sent: dict[int, int] = {}      # user id -> badge last pushed
        self._badge_due: dict[int, float] = {}     # user id -> when to look again
        self._badge_at: dict[int, float] = {}      # user id -> when a badge-only push last went out
        self._recent: dict[tuple[int, str], dict] = {}  # (user, Message-ID) -> the new-mail push that announced it
        self._lock = threading.Lock()
        self._marks: list[threading.Event] = []
        if self.apns.enabled:
            log.info("push: APNs ready (topic %s)", self.apns.topic)
        else:
            log.info("push: no APNs key configured; iPhone pushes are off")
        threading.Thread(target=self._loop, name="push", daemon=True).start()

    # ------------------------------------------------------------------ devices
    def register(self, user_id: int, token: str, environment: str, session: str | None) -> None:
        token = "".join(c for c in token.lower() if c in "0123456789abcdef")
        if not 32 <= len(token) <= 200:
            raise ValueError("bad device token")
        env = environment if environment in HOSTS else "production"
        self.db.x("INSERT INTO push_devices(token, user_id, environment, session, created, last_ok) "
                  "VALUES(?,?,?,?,?,NULL) ON CONFLICT(token) DO UPDATE SET user_id=excluded.user_id, "
                  "environment=excluded.environment, session=excluded.session",
                  (token, user_id, env, session, time.time()))
        with self._lock:
            self._badge_sent.pop(user_id, None)

    def unregister(self, user_id: int, token: str | None = None, session: str | None = None) -> None:
        if token:
            self.db.x("DELETE FROM push_devices WHERE user_id=? AND token=?", (user_id, token.lower()))
        elif session:
            self.db.x("DELETE FROM push_devices WHERE user_id=? AND session=?", (user_id, session))

    def devices(self, user_id: int):
        """The user's iPhones whose sign-in still exists (signing out, a password change or removing the
        user ends the session, and with it that phone's pushes)."""
        self.db.x("DELETE FROM push_devices WHERE user_id=? AND session NOT IN (SELECT token_hash FROM sessions)",
                  (user_id,))
        return self.db.q("SELECT token, environment FROM push_devices WHERE user_id=?", (user_id,))

    def unread(self, user_id: int) -> int:
        return self.db.one("SELECT COALESCE(SUM(f.unread),0) n FROM folders f JOIN accounts a ON a.id=f.account_id "
                           "WHERE a.user_id=? AND f.special='inbox'", (user_id,))["n"]

    # ------------------------------------------------------------------ events (any thread)
    def on_event(self, user_id: int, event: dict) -> None:
        if not self.apns.enabled:
            return
        kind = event.get("type")
        if kind == "new":
            self._queue.put(("new", user_id, event))

        elif kind == "calendar" and event.get("change") and event.get("message_id"):
            self._queue.put(("note", user_id, {
                "body": "An event was cancelled" if event["action"] == "cancelled" else "An event changed",
                "event": event["id"], "message": event["message_id"], "collapse": f"event-{event['id']}"}))

        elif kind in ("sent", "scheduled") and event.get("status") == "failed":
            self._queue.put(("note", user_id, {
                "body": "A mail couldn't be sent. " + ("It's in Drafts." if event.get("draft") else "Open MailHub to try again."),
                "collapse": f"send-{event['id']}"}))

        elif kind in ("folder", "folders"):
            with self._lock:  # a burst of folder events -> one look, at most every BADGE_GAP_S
                when = max(time.time() + 3, self._badge_at.get(user_id, 0) + BADGE_GAP_S)
                self._badge_due.setdefault(user_id, when)

    def drain(self, timeout: float = 5) -> None:
        """Tests: wait until everything queued so far is sent."""
        done = threading.Event()
        self._marks.append(done)
        self._queue.put(None)
        done.wait(timeout)

    # ------------------------------------------------------------------ sender thread
    def _loop(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=2)
            except queue.Empty:
                item = "tick"
            try:
                if isinstance(item, tuple):
                    {"junked": self._junked, "note": self._note}.get(item[0], self._new)(item[1], item[2])
                self._badges()  # after every item too: a steady stream of items must not starve the badge
                if item is None and self._marks:
                    self._marks.pop(0).set()
            except Exception as exc:  # noqa: BLE001  one failed push must not stop the others
                log.warning("push failed: %s: %s", type(exc).__name__, exc)

    def _send_all(self, user_id: int, payload: dict, priority: int, collapse_id: str | None, note: str) -> int:
        ok = 0
        for d in self.devices(user_id):
            res = self.apns.send(d["token"], d["environment"], payload, priority, collapse_id)
            if res == "ok":
                ok += 1
                self.db.x("UPDATE push_devices SET last_ok=? WHERE token=?", (time.time(), d["token"]))
            elif res == "gone":
                log.info("push: dropped a device token Apple no longer accepts")
                self.db.x("DELETE FROM push_devices WHERE token=?", (d["token"],))
        if ok:
            log.info("push sent: %s to %d device(s)", note, ok)
        return ok

    def _new(self, user_id: int, event: dict) -> None:
        if not self.devices(user_id):
            return
        items = event.get("items") or []
        count = int(event.get("count") or len(items))
        badge = self.unread(user_id)
        ids = [int(i["id"]) for i in items if "id" in i][:5]
        urgent = False
        if self.urgency is not None:
            try:
                urgent = any(self.urgency.judge(ids).values())
            except Exception as exc:  # noqa: BLE001  never lose a push over the judgement
                log.warning("urgency failed: %s: %s", type(exc).__name__, exc)
        aps = {"alert": {"title": "MailHub", "body": "New mail" if count == 1 else f"{count} new messages"},
               "badge": badge, "sound": "default", "mutable-content": 1, "thread-id": "mail"}
        if urgent:
            aps["interruption-level"] = "time-sensitive"
            aps["relevance-score"] = 1.0
        payload = {"aps": aps, "ids": ids, "count": count}
        collapse = f"new-{ids[0]}" if ids else None   # lets a later push replace this one (_junked)
        if self._send_all(user_id, payload, 10, collapse, f"{count} new" + (" (time-sensitive)" if urgent else "")):
            with self._lock:
                self._badge_sent[user_id] = badge
                self._badge_due.pop(user_id, None)
            if collapse:
                self._remember(user_id, ids, count, collapse)

    def _note(self, user_id: int, n: dict) -> None:
        """A plain notification: like new mail it carries no title or subject; the phone asks MailHub for them."""
        aps = {"alert": {"title": "MailHub", "body": n["body"]}, "sound": "default", "mutable-content": 1, "thread-id": "calendar"
               if n.get("event") else "mail"}
        payload = {"aps": aps, **{k: n[k] for k in ("event", "message") if n.get(k)}}
        self._send_all(user_id, payload, 10, n["collapse"], "calendar change" if n.get("event") else "send failed")

    def _remember(self, user_id: int, ids: list[int], count: int, collapse: str) -> None:
        marks = ",".join("?" * len(ids))
        rows = self.db.q(f"SELECT id, msgid FROM messages WHERE id IN ({marks}) AND msgid IS NOT NULL", ids)
        sent = {"collapse": collapse, "ids": list(ids), "count": count, "msgid": {r["id"]: r["msgid"] for r in rows},
                "junked": {}, "at": time.time()}
        with self._lock:
            now = time.time()
            for k in [k for k, v in self._recent.items() if now - v["at"] > RECENT_S]:
                del self._recent[k]
            for r in rows:
                self._recent[(user_id, r["msgid"])] = sent

    # ------------------------------------------------------------------ mail moved to Junk after its push
    def moved_to_junk(self, user_id: int, provider: str, items: list[tuple[int, str]]) -> None:
        """New rows in Junk (imap_sync._arrived_in_junk): if a push announced any of them, replace it."""
        if not self.apns.enabled:
            return
        with self._lock:
            hit = [(i, m) for i, m in items if (user_id, m) in self._recent]
        if hit:
            self._queue.put(("junked", user_id, {"provider": provider, "items": hit}))

    def _junked(self, user_id: int, event: dict) -> None:
        """Replaces the push that announced mail which then went to Junk (Outlook's filter acting a minute late):
        quietly, with the mail's place now, so the notification doesn't point at mail the Inbox doesn't have."""
        touched = []
        with self._lock:
            for new_id, msgid in event.get("items") or []:
                sent = self._recent.get((user_id, msgid))
                if sent is not None and time.time() - sent["at"] <= RECENT_S:
                    sent["junked"][msgid] = new_id
                    if sent not in touched:
                        touched.append(sent)
        provider = event.get("provider") or "your provider"
        for sent in touched:
            left = [i for i in sent["ids"] if sent["msgid"].get(i) not in sent["junked"]]
            moved = list(sent["junked"].values())
            badge = self.unread(user_id)
            aps = {"badge": badge, "mutable-content": 1, "thread-id": "mail", "interruption-level": "passive"}
            if left:   # some of what it announced is still in the Inbox: announce those, quietly
                n = max(len(left), sent["count"] - len(moved))
                aps["alert"] = {"title": "MailHub", "body": "New mail" if n == 1 else f"{n} new messages"}
                payload = {"aps": aps, "ids": left, "count": n}
            else:
                n = len(moved)
                aps["alert"] = {"title": "MailHub", "body": (f"Moved to Junk in {provider}" if n == 1 else
                                                             f"{n} new messages were moved to Junk in {provider}")}
                payload = {"aps": aps, "junked": moved[:5], "provider": provider}
                if n == 1:
                    payload["message"] = moved[0]   # a tap opens it where it is now
            self._send_all(user_id, payload, 10, sent["collapse"], f"replaced: {len(moved)} moved to junk")

    def _badges(self) -> None:
        now = time.time()
        with self._lock:
            due = [u for u, t in self._badge_due.items() if t <= now]
            for u in due:
                self._badge_due.pop(u, None)
        for u in due:
            badge = self.unread(u)
            with self._lock:
                if self._badge_sent.get(u) == badge:
                    continue
            if not self.devices(u):
                continue
            # badge only: shows nothing, low priority (Apple delivers it when convenient)
            if self._send_all(u, {"aps": {"badge": badge}}, 5, "badge", f"badge {badge}"):
                with self._lock:
                    self._badge_sent[u] = badge
                    self._badge_at[u] = now
