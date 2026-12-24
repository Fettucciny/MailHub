"""One worker thread per mail account: IMAP sync, IDLE push, actions, sending.

All IMAP work for an account happens on its worker thread (calls from the web server are queued
with `call`), so there's never more than one command connection per account plus one IDLE
connection on the Inbox.
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import queue
import smtplib
import socket
import ssl
import threading
import time
from email.message import EmailMessage

import imapclient
from imapclient.exceptions import IMAPClientAbortError, IMAPClientError, LoginError

from . import mime, risk, threads
from .msoauth import OAuthError, xoauth2
from .security import tls_context
from .providers import PRESETS, SKIP_SPECIAL, SPECIAL_FLAGS, SPECIAL_NAMES, skipped_path

log = logging.getLogger("mailhub.sync")

INBOX_EVERY = 120
JUNK_EVERY = 180
OTHER_EVERY = 600
FLAG_RETRY = (20, 60, 180, 600, 1800)   # seconds between tries of a read/flag change the server refused
FOLDERS_EVERY = 1800
BODY_DAYS = 30          # bodies (search text, spam check) are cached for mail this recent
BODY_BATCH = 40
MAX_BODY = 25 * 1024 * 1024


class AuthFailed(RuntimeError):
    pass


class _Call:
    __slots__ = ("fn", "args", "kw", "fut")

    def __init__(self, fn, args, kw):
        self.fn, self.args, self.kw = fn, args, kw
        self.fut = concurrent.futures.Future()


class AccountWorker(threading.Thread):
    def __init__(self, app, account_id: int):
        super().__init__(name=f"acct-{account_id}", daemon=True)
        self.app = app
        self.db = app.db
        self.account_id = account_id
        self.calls: queue.Queue = queue.Queue()
        self.stop_flag = threading.Event()
        self.c: imapclient.IMAPClient | None = None
        self.selected: tuple[str, bool] | None = None
        self.due: dict[int, float] = {}
        self.folders_due = 0.0
        self.idler: Idler | None = None
        self.caps: set[bytes] = set()
        self.pending_new: list[int] = []
        self.flag_retry: dict[tuple[int, str], list] = {}   # (message id, flag) -> [on, tries, next try]

    # ------------------------------------------------------------------ plumbing
    @property
    def acct(self):
        return self.db.one("SELECT * FROM accounts WHERE id=?", (self.account_id,))

    def call(self, fn, *args, **kw) -> concurrent.futures.Future:
        c = _Call(fn, args, kw)
        self.calls.put(c)
        return c.fut

    def poke(self, special: str = "inbox") -> None:
        for f in self.db.q("SELECT id FROM folders WHERE account_id=? AND special=?", (self.account_id, special)):
            self.due[f["id"]] = 0
        self.calls.put(None)

    def stop(self) -> None:
        self.stop_flag.set()
        self.calls.put(None)
        if self.idler:
            self.idler.stop()

    def _status(self, status: str, error: str | None = None) -> None:
        a = self.acct
        if a and (a["status"] != status or a["error"] != error):
            self.db.x("UPDATE accounts SET status=?, error=? WHERE id=?", (status, error, self.account_id))
            self.app.hub.publish(a["user_id"], {"type": "account", "id": self.account_id, "status": status,
                                                "error": error})
            log.info("account %s: %s %s", self.account_id, status, error or "")

    def _run_calls(self, block_for: float = 0) -> None:
        """Runs queued calls; waits up to `block_for` seconds for more. A poke (None) ends the wait."""
        deadline = time.time() + block_for
        while not self.stop_flag.is_set():
            timeout = deadline - time.time()
            try:
                item = self.calls.get(timeout=timeout) if timeout > 0 else self.calls.get_nowait()
            except queue.Empty:
                return
            if item is None:
                deadline = 0
                continue
            if item.fut.set_running_or_notify_cancel():
                try:
                    try:
                        res = item.fn(*item.args, **item.kw)
                    except (OSError, IMAPClientAbortError):
                        # the server dropped the connection while we were idle: once more on a fresh one
                        self._drop_connection()
                        res = item.fn(*item.args, **item.kw)
                    item.fut.set_result(res)
                except BaseException as e:  # noqa: BLE001 - handed back to the caller
                    item.fut.set_exception(e)
                    if isinstance(e, (OSError, IMAPClientAbortError)):
                        self._drop_connection()

    # ------------------------------------------------------------------ connection
    def _connect(self) -> imapclient.IMAPClient:
        a = self.acct
        c = imapclient.IMAPClient(a["imap_host"], port=a["imap_port"], ssl=True,
                                  ssl_context=tls_context(a["imap_host"]), timeout=90)
        try:
            if a["kind"] == "microsoft":
                c.oauth2_login(a["username"], self.app.ms_access_token(a))
            else:
                c.login(a["username"], self.app.vault.open(a["secret_enc"]))
        except (LoginError, OAuthError) as e:
            try:
                c.shutdown()
            except Exception:
                pass
            raise AuthFailed(str(e)) from e
        self.caps = set(c.capabilities())
        return c

    def conn(self) -> imapclient.IMAPClient:
        if self.c is None:
            self.c = self._connect()
            self.selected = None
        return self.c

    def _drop_connection(self) -> None:
        if self.c is not None:
            try:
                self.c.logout()
            except Exception:
                pass
        self.c = None
        self.selected = None

    def select(self, path: str, readonly: bool = True) -> dict:
        c = self.conn()
        if self.selected == (path, readonly):
            return {}
        info = c.select_folder(path, readonly=readonly)
        self.selected = (path, readonly)
        return info

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        backoff = 15
        self.healthy = False
        while not self.stop_flag.is_set():
            try:
                self.conn()
                if self.acct["status"] != "ok":
                    self._status("syncing")
                self._loop()
            except AuthFailed as e:
                self._drop_connection()
                self._status("auth_error", str(e)[:300])
                self._fail_pending("Sign-in failed: " + str(e)[:200])
                self._run_calls(900)
            except (OSError, IMAPClientError, socket.error) as e:
                self._drop_connection()
                if self.healthy:
                    # servers close idle connections now and then: reconnect at once, quietly
                    log.info("account %s: connection lost (%s), reconnecting", self.account_id, e)
                    self.healthy = False
                    backoff = 15
                    continue
                self._status("offline", f"{type(e).__name__}: {e}"[:300])
                self._run_calls(backoff)
                backoff = min(backoff * 2, 300)
            except Exception as e:  # noqa: BLE001 - keep the worker alive
                log.exception("account %s crashed", self.account_id)
                self._drop_connection()
                self._status("error", f"{type(e).__name__}: {e}"[:300])
                self._run_calls(60)
        self._drop_connection()

    def _fail_pending(self, msg: str) -> None:
        while True:
            try:
                item = self.calls.get_nowait()
            except queue.Empty:
                return
            if item and item.fut.set_running_or_notify_cancel():
                item.fut.set_exception(RuntimeError(msg))

    def _loop(self) -> None:
        first = True
        while not self.stop_flag.is_set():
            t = time.time()
            if t >= self.folders_due:
                self.sync_folder_list()
                self.folders_due = t + FOLDERS_EVERY
            for f in self._sync_folders():
                if self.stop_flag.is_set():
                    return
                if self.due.get(f["id"], 0) <= time.time():
                    self.sync_folder(f)
                    self._run_calls()
            self.cache_bodies()
            self._announce_new()
            self.healthy = True
            if first:
                self._status("ok")
                self._start_idler()
                first = False
            elif self.acct["status"] != "ok":
                self._status("ok")
            self._retry_flags()
            nxt = min([self.due.get(f["id"], 0) for f in self._sync_folders()] + [self.folders_due]
                      + [r[2] for r in self.flag_retry.values()])
            wait = max(1.0, min(nxt - time.time(), 600))
            self._run_calls(wait)
            if wait >= 300:
                self.conn().noop()  # keep the command connection alive (servers drop idle ones ~30 min)

    def _start_idler(self) -> None:
        if b"IDLE" in self.caps and (self.idler is None or not self.idler.is_alive()):
            inbox = self.db.one("SELECT path FROM folders WHERE account_id=? AND special='inbox'", (self.account_id,))
            if inbox:
                self.idler = Idler(self, inbox["path"])
                self.idler.start()

    def _sync_folders(self):
        rows = self.db.q("SELECT * FROM folders WHERE account_id=? ORDER BY CASE special WHEN 'inbox' THEN 0 "
                         "WHEN 'junk' THEN 1 WHEN 'sent' THEN 2 ELSE 3 END, path", (self.account_id,))
        return [r for r in rows if r["special"] not in SKIP_SPECIAL and r["special"] != "noselect"]

    # ------------------------------------------------------------------ folders
    def sync_folder_list(self) -> None:
        c = self.conn()
        seen = set()
        a = self.acct
        for flags, delim, name in c.list_folders():
            flags = set(flags)
            special = None
            for fl in flags:
                if fl in SPECIAL_FLAGS:
                    special = SPECIAL_FLAGS[fl]
            leaf = name.split(delim.decode() if isinstance(delim, bytes) else (delim or "/"))[-1]
            if name.upper() == "INBOX":
                special = "inbox"
            if special is None:
                special = SPECIAL_NAMES.get(leaf.lower()) if leaf.lower() != "inbox" else None
            if b"\\Noselect" in flags or b"\\NonExistent" in flags:
                special = "noselect"
            if skipped_path(name, delim.decode() if isinstance(delim, bytes) else delim):
                continue
            seen.add(name)
            d = delim.decode() if isinstance(delim, bytes) else delim
            self.db.x("INSERT INTO folders(account_id, path, name, delim, special) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(account_id, path) DO UPDATE SET name=excluded.name, delim=excluded.delim, "
                      "special=excluded.special", (self.account_id, name, leaf, d, special))
        # when both a flagged and a name-matched folder exist, keep the special on one only (prefer flag)
        self._drop_folders(seen)
        self.app.hub.publish(a["user_id"], {"type": "folders", "account_id": self.account_id})

    def _drop_folders(self, keep: set) -> None:
        """Forgets folders that are gone (or now skipped), with their messages' search entries and cache."""
        for row in self.db.q("SELECT id, path FROM folders WHERE account_id=?", (self.account_id,)):
            if row["path"] not in keep:
                self._forget([r["id"] for r in self.db.q("SELECT id FROM messages WHERE folder_id=?", (row["id"],))])
                self.db.x("DELETE FROM folders WHERE id=?", (row["id"],))

    # ------------------------------------------------------------------ one folder
    def sync_folder(self, f) -> None:
        special = f["special"]
        every = INBOX_EVERY if special == "inbox" else JUNK_EVERY if special == "junk" else OTHER_EVERY
        self.due[f["id"]] = time.time() + every
        try:
            self._sync_folder(f)
        except (IMAPClientAbortError, OSError):
            # the server had closed the idle connection: sync this folder again right after reconnecting, not a
            # whole round later (each poll found a dead connection, so a Junk folder could go unsynced for good)
            self.due[f["id"]] = 0
            raise

    def _sync_folder(self, f) -> None:
        c = self.conn()
        self.selected = None
        try:
            info = self.select(f["path"], readonly=True)
        except IMAPClientAbortError:
            raise  # connection lost: let the worker reconnect
        except IMAPClientError as e:
            log.info("account %s: can't open %s: %s", self.account_id, f["path"], e)
            return
        uidvalidity = int(info.get(b"UIDVALIDITY", 0) or 0)
        if f["uidvalidity"] is not None and uidvalidity != f["uidvalidity"]:
            ids = [r["id"] for r in self.db.q("SELECT id FROM messages WHERE folder_id=?", (f["id"],))]
            self._forget(ids)
        first_sync = f["synced_at"] is None or (f["uidvalidity"] is not None and uidvalidity != f["uidvalidity"])
        self.db.x("UPDATE folders SET uidvalidity=? WHERE id=?", (uidvalidity, f["id"]))
        uids = set(c.search(["ALL"])) if int(info.get(b"EXISTS", 0) or 0) else set()
        existing = {r["uid"]: r for r in self.db.q(
            "SELECT id, uid, seen, flagged, answered FROM messages WHERE folder_id=?", (f["id"],))}
        gone = [r["id"] for u, r in existing.items() if u not in uids]
        changed = bool(gone)
        if gone:
            self._forget(gone)
            if f["special"] == "inbox":   # gone from the Inbox: look in Junk now, not in 3 minutes (_arrived_in_junk)
                for j in self.db.q("SELECT id FROM folders WHERE account_id=? AND special='junk'", (self.account_id,)):
                    self.due[j["id"]] = 0
        new = sorted(uids - set(existing), reverse=True)
        a = self.acct
        new_ids: list[int] = []
        for i in range(0, len(new), 250):
            batch = new[i:i + 250]
            new_ids += self._fetch_headers(f, batch, notify=not first_sync, user_id=a["user_id"])
            changed = True
            if i and i % 2000 == 0:
                self._publish_folder(f, a)
            self._run_calls()
            if self.selected != (f["path"], True):
                self.select(f["path"], readonly=True)
        # flag changes on known messages (all of them for normal folders, the newest 2000 otherwise)
        known = sorted(set(existing) & uids)
        if len(known) > 4000:
            known = known[-2000:]
        for i in range(0, len(known), 1000):
            chunk = known[i:i + 1000]
            data = c.fetch(chunk, ["FLAGS"])
            updates = []
            for uid, d in data.items():
                fl = set(d.get(b"FLAGS", ()))
                s, fg, an = int(imapclient.SEEN in fl), int(imapclient.FLAGGED in fl), int(imapclient.ANSWERED in fl)
                r = existing.get(uid)
                if r and self.flag_retry:   # a change the server hasn't taken yet stays as the user made it
                    s, fg, an = (int(self.flag_retry[k][0]) if (k := (r["id"], name)) in self.flag_retry else v
                                 for name, v in (("seen", s), ("flagged", fg), ("answered", an)))
                if r and (r["seen"], r["flagged"], r["answered"]) != (s, fg, an):
                    updates.append((s, fg, an, r["id"]))
            if updates:
                self.db.many("UPDATE messages SET seen=?, flagged=?, answered=? WHERE id=?", updates)
                changed = True
        total = len(uids)
        unread = self.db.one("SELECT COUNT(*) n FROM messages WHERE folder_id=? AND seen=0", (f["id"],))["n"]
        if changed or total != f["total"] or unread != f["unread"] or first_sync:
            self.db.x("UPDATE folders SET total=?, unread=?, synced_at=? WHERE id=?",
                      (total, unread, time.time(), f["id"]))
            self._publish_folder(f, a)
        else:
            self.db.x("UPDATE folders SET synced_at=? WHERE id=?", (time.time(), f["id"]))
        if new_ids and f["special"] == "sent":
            self._learn_sent(new_ids, a["user_id"])

    def _publish_folder(self, f, a) -> None:
        self.app.hub.publish(a["user_id"], {"type": "folder", "account_id": self.account_id, "folder_id": f["id"]})

    def _fetch_headers(self, f, uids: list[int], notify: bool, user_id: int) -> list[int]:
        data = self.c.fetch(uids, ["FLAGS", "INTERNALDATE", "RFC822.SIZE", mime.HEADER_FETCH])
        rows = []
        for uid, d in data.items():
            hdr = b""
            for k, v in d.items():
                if isinstance(k, bytes) and k.startswith(b"BODY[HEADER"):
                    hdr = v or b""
            h = mime.parse_headers(hdr)
            fl = set(d.get(b"FLAGS", ()))
            idate = d.get(b"INTERNALDATE")
            date = h["date"] or (idate.timestamp() if idate else time.time())
            if idate and abs(idate.timestamp() - date) > 86400 * 2:
                date = idate.timestamp()  # forged or broken Date: headers sort by arrival
            rows.append((f["id"], self.account_id, uid, h["msgid"], h["subject"], h["from_name"], h["from_addr"],
                         json.dumps(h["to"], ensure_ascii=False), json.dumps(h["cc"], ensure_ascii=False),
                         h["reply_to"], h["refs"][:2000], date, d.get(b"RFC822.SIZE", 0),
                         int(imapclient.SEEN in fl), int(imapclient.FLAGGED in fl), int(imapclient.ANSWERED in fl),
                         h["has_att"], h["list_unsub"], h["auth_pass"], time.time()))
        ids = []
        msgids = []
        with self.db.tx() as cx:
            for r in rows:
                cur = cx.execute(
                    "INSERT OR IGNORE INTO messages(folder_id, account_id, uid, msgid, subject, from_name, from_addr, "
                    "to_json, cc_json, reply_to, refs, date, size, seen, flagged, answered, has_att, list_unsub, "
                    "auth_pass, added) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
                if cur.rowcount:
                    ids.append(cur.lastrowid)
                    msgids.append(r[3])
                    cx.execute("INSERT INTO msg_fts(rowid, subject, sender, body) VALUES(?,?,?,?)",
                               (cur.lastrowid, r[4], f"{r[5]} {r[6]}", ""))
            threads.assign(cx, ids)
        if notify and f["special"] == "inbox" and ids:
            self.pending_new += ids  # announced after the spam check (_announce_new)
        if notify and f["special"] == "junk" and ids:
            self._arrived_in_junk([(i, m) for i, m in zip(ids, msgids) if m])
        return ids

    def _arrived_in_junk(self, items: list[tuple[int, str]]) -> None:
        """New rows in Junk. MailHub's own moves keep their row (_relocate), so a new row whose mail was in the
        Inbox a moment ago was moved by the provider or another mail app: Outlook moved two UPS notices to Junk
        a minute after they arrived (2026-12-16), after their push had gone out and before anything showed them."""
        if not items:
            return
        user_id = self.acct["user_id"]
        try:
            self.app.spam.provider_moved_to_junk(self.account_id, items)
        except Exception:  # noqa: BLE001
            log.exception("trial: couldn't note mail moved to junk")
        try:
            self.app.pusher.moved_to_junk(user_id, self.app.spam.provider_name(self.acct), items)
        except Exception:  # noqa: BLE001
            log.exception("push: couldn't update a push for mail moved to junk")

    def _announce_new(self) -> None:
        ids, self.pending_new = self.pending_new, []
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        # suspicious mail (risk.py) is never announced: the user got a push for a fake Robinhood mail (2026-12-16)
        fresh = self.db.q(f"SELECT m.id, m.from_name, m.from_addr, m.subject FROM messages m JOIN folders f ON "
                          f"f.id=m.folder_id WHERE m.id IN ({marks}) AND m.seen=0 AND f.special='inbox' AND m.date>? "
                          f"AND (m.risk IS NULL OR m.risk<?) ORDER BY m.date DESC",
                          (*ids, time.time() - 86400, risk.SUSPICIOUS))
        if fresh:
            self.app.hub.publish(self.acct["user_id"], {
                "type": "new", "account_id": self.account_id, "count": len(fresh),
                "items": [{"id": r["id"], "from": r["from_name"] or r["from_addr"], "subject": r["subject"]}
                          for r in fresh[:5]]})

    def _learn_sent(self, ids: list[int], user_id: int) -> None:
        marks = ",".join("?" * len(ids))
        addrs = {}
        for r in self.db.q(f"SELECT to_json, cc_json FROM messages WHERE id IN ({marks})", ids):
            for a in json.loads(r["to_json"] or "[]") + json.loads(r["cc_json"] or "[]"):
                if a.get("email"):
                    addrs[a["email"]] = addrs.get(a["email"], 0) + 1
        self.db.many("INSERT INTO sent_addrs(user_id, addr, n) VALUES(?,?,?) ON CONFLICT(user_id, addr) "
                     "DO UPDATE SET n=n+excluded.n", [(user_id, k, v) for k, v in addrs.items()])

    def _forget(self, ids: list[int]) -> None:
        for i in ids:
            try:
                os.remove(self.app.cache_path(self.account_id, i))
            except OSError:
                pass
        self.db.delete_message_rows(ids)

    # ------------------------------------------------------------------ bodies
    def cache_bodies(self) -> None:
        """Download recent bodies (newest first): search text, snippets, and the spam check."""
        since = time.time() - BODY_DAYS * 86400
        rows = self.db.q(
            "SELECT m.id, m.uid, m.folder_id, f.path, f.special FROM messages m JOIN folders f ON f.id=m.folder_id "
            "WHERE m.account_id=? AND m.body_cached=0 AND m.date>? AND m.size<? "
            "AND f.special IS NOT 'trash' ORDER BY m.date DESC LIMIT ?",
            (self.account_id, since, MAX_BODY, BODY_BATCH))
        if not rows:
            return
        done = []
        by_folder: dict[str, list] = {}
        for r in rows:
            by_folder.setdefault(r["path"], []).append(r)
        for path, items in by_folder.items():
            try:
                self.select(path, readonly=True)
                data = self.c.fetch([r["uid"] for r in items], ["BODY.PEEK[]"])
            except IMAPClientAbortError:
                raise  # connection lost: let the worker reconnect
            except IMAPClientError as e:
                log.debug("body fetch failed in %s: %s", path, e)
                continue
            for r in items:
                raw = (data.get(r["uid"]) or {}).get(b"BODY[]")
                if raw is None:
                    self.db.x("UPDATE messages SET body_cached=2 WHERE id=?", (r["id"],))
                    continue
                done.append(self._store_body(r["id"], raw))
            self._run_calls()
        done = [d for d in done if d]
        if done:
            self.app.spam.after_bodies(self, done)

    def _store_body(self, msg_id: int, raw: bytes) -> dict | None:
        path = self.app.cache_path(self.account_id, msg_id)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(raw)
        try:
            p = mime.Parsed(raw)
        except Exception:
            self.db.x("UPDATE messages SET body_cached=1 WHERE id=?", (msg_id,))
            return None
        text = p.plain_for_index()
        has_att = int(any(not a["inline"] for a in p.attachments))
        row = self.db.one("SELECT subject, from_name, from_addr FROM messages WHERE id=?", (msg_id,))
        if row is None:
            return None
        with self.db.tx() as cx:
            cx.execute("UPDATE messages SET body_cached=1, snippet=?, has_att=? WHERE id=?",
                       (mime.snippet(text), has_att, msg_id))
            cx.execute("DELETE FROM msg_fts WHERE rowid=?", (msg_id,))
            cx.execute("INSERT INTO msg_fts(rowid, subject, sender, body) VALUES(?,?,?,?)",
                       (msg_id, row["subject"], f"{row['from_name']} {row['from_addr']}", text))
        return {"id": msg_id, "text": text}

    def raw(self, msg_id: int) -> bytes:
        """The message source, from the cache or the server (runs on the worker thread)."""
        path = self.app.cache_path(self.account_id, msg_id)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
        r = self.db.one("SELECT m.uid, f.path FROM messages m JOIN folders f ON f.id=m.folder_id WHERE m.id=?",
                        (msg_id,))
        if r is None:
            raise KeyError("message not found")
        self.select(r["path"], readonly=True)
        data = self.c.fetch([r["uid"]], ["BODY.PEEK[]"])
        raw = (data.get(r["uid"]) or {}).get(b"BODY[]")
        if raw is None:
            raise KeyError("message no longer on the server")
        self._store_body(msg_id, raw)
        return raw

    # ------------------------------------------------------------------ actions (worker thread)
    def _rows(self, ids):
        marks = ",".join("?" * len(ids))
        return self.db.q(f"SELECT m.id, m.uid, m.msgid, m.folder_id, m.seen, f.path, f.special FROM messages m "
                         f"JOIN folders f ON f.id=m.folder_id WHERE m.id IN ({marks}) AND m.account_id=?",
                         (*ids, self.account_id))

    def set_flag(self, ids: list[int], flag: str, on: bool) -> None:
        fl = {"seen": imapclient.SEEN, "flagged": imapclient.FLAGGED, "answered": imapclient.ANSWERED}[flag]
        groups: dict[str, list] = {}
        for r in self._rows(ids):
            groups.setdefault(r["path"], []).append(r)
        touched = set()
        for path, rows in groups.items():
            uids = [r["uid"] for r in rows]
            try:
                self.select(path, readonly=False)
                (self.c.add_flags if on else self.c.remove_flags)(uids, [fl])
                for r in rows:
                    self.flag_retry.pop((r["id"], flag), None)
            except IMAPClientAbortError:
                raise  # connection lost: _run_calls tries again on a fresh one
            except IMAPClientError as e:
                # refused for now (Outlook: "[THROTTLED]"): keep the change here and send it again in a while
                self.selected = None
                self._flag_later(rows, flag, on, e)
            self.db.many(f"UPDATE messages SET {flag}=? WHERE id=?", [(int(on), r["id"]) for r in rows])
            touched.add(rows[0]["folder_id"])
        self._recount(touched)

    def _flag_later(self, rows, flag: str, on: bool, err) -> None:
        for r in rows:
            old = self.flag_retry.get((r["id"], flag))
            tries = old[1] if old and old[0] == on else 0
            if tries >= len(FLAG_RETRY):
                self.flag_retry.pop((r["id"], flag), None)   # given up: the next sync shows what the server has
                log.warning("account %s: %s not saved on the server: %s", self.account_id, flag, err)
                continue
            self.flag_retry[(r["id"], flag)] = [on, tries + 1, time.time() + FLAG_RETRY[tries]]
            log.info("account %s: %s refused (%s), trying again in %d s", self.account_id, flag, err, FLAG_RETRY[tries])

    def _retry_flags(self) -> None:
        groups: dict[tuple[str, bool], list[int]] = {}
        for (mid, flag), (on, _, at) in self.flag_retry.items():
            if at <= time.time():
                groups.setdefault((flag, on), []).append(mid)
        for (flag, on), ids in groups.items():
            known = {r["id"] for r in self._rows(ids)}
            for mid in ids:
                if mid not in known:
                    del self.flag_retry[(mid, flag)]   # the message is gone
            if known:
                self.set_flag(sorted(known), flag, on)

    def _recount(self, folder_ids) -> None:
        a = self.acct
        for fid in folder_ids:
            self.db.x("UPDATE folders SET unread=(SELECT COUNT(*) FROM messages WHERE folder_id=? AND seen=0), "
                      "total=(SELECT COUNT(*) FROM messages WHERE folder_id=?) WHERE id=?", (fid, fid, fid))
            self.app.hub.publish(a["user_id"], {"type": "folder", "account_id": self.account_id, "folder_id": fid})

    def folder_for(self, special: str, create_name: str | None = None):
        a = self.acct
        if special == "archive" and a["archive_folder"]:
            r = self.db.one("SELECT * FROM folders WHERE account_id=? AND path=?", (self.account_id, a["archive_folder"]))
            if r:
                return r
        if special == "archive":
            # a folder literally named Archive first (the user's Gmail habit), then \Archive, then Gmail's All Mail
            for sql in ("SELECT * FROM folders WHERE account_id=? AND lower(path)='archive'",
                        "SELECT * FROM folders WHERE account_id=? AND special='archive'",
                        "SELECT * FROM folders WHERE account_id=? AND special='all'"):
                r = self.db.one(sql, (self.account_id,))
                if r:
                    return r
        else:
            r = self.db.one("SELECT * FROM folders WHERE account_id=? AND special=? ORDER BY length(path)",
                            (self.account_id, special))
            if r:
                return r
        if create_name:
            self.conn().create_folder(create_name)
            self.sync_folder_list()
            return self.db.one("SELECT * FROM folders WHERE account_id=? AND path=?", (self.account_id, create_name))
        return None

    def move(self, ids: list[int], dest_folder_id: int) -> list[tuple[int, int]]:
        """Moves messages; returns [(message id, previous folder id)] for Undo. Rows keep their id."""
        dest = self.db.one("SELECT * FROM folders WHERE id=? AND account_id=?", (dest_folder_id, self.account_id))
        if dest is None:
            raise ValueError("folder not found")
        groups: dict[int, list] = {}
        for r in self._rows(ids):
            if r["folder_id"] != dest_folder_id:
                groups.setdefault(r["folder_id"], []).append(r)
        moved = []
        c = self.conn()
        for fid, rows in groups.items():
            self.select(rows[0]["path"], readonly=False)
            uids = [r["uid"] for r in rows]
            if b"MOVE" in self.caps:
                c.move(uids, dest["path"])
            else:
                c.copy(uids, dest["path"])
                c.add_flags(uids, [imapclient.DELETED])
                if b"UIDPLUS" in self.caps:
                    c.uid_expunge(uids)
                else:
                    c.expunge()
            moved += [(r, fid) for r in rows]
        self._relocate([r for r, _ in moved], dest)
        self._recount(set(groups) | {dest_folder_id})
        return [(r["id"], fid) for r, fid in moved]

    def _relocate(self, rows, dest) -> None:
        """Find moved messages' new UIDs in the destination (by Message-ID) and update their rows."""
        if not rows:
            return
        self.select(dest["path"], readonly=True)
        taken = {r["uid"] for r in self.db.q("SELECT uid FROM messages WHERE folder_id=?", (dest["id"],))}
        lost = []
        for r in rows:
            uid = None
            if r["msgid"]:
                try:
                    found = [u for u in self.c.search(["HEADER", "Message-ID", r["msgid"]]) if u not in taken]
                    uid = max(found) if found else None
                except IMAPClientAbortError:
                    raise  # connection lost: let the worker reconnect
                except IMAPClientError:
                    uid = None
            if uid is None:
                lost.append(r["id"])
                continue
            taken.add(uid)
            self.db.x("UPDATE messages SET folder_id=?, uid=? WHERE id=?", (dest["id"], uid, r["id"]))
        if lost:
            self._forget(lost)
            self.due[dest["id"]] = 0

    def delete(self, ids: list[int], permanently: bool = False) -> list[tuple[int, int]]:
        rows = self._rows(ids)
        trash = self.folder_for("trash")
        perm = [r for r in rows if permanently or trash is None or r["folder_id"] == trash["id"]]
        perm_ids = {r["id"] for r in perm}
        rest = [r["id"] for r in rows if r["id"] not in perm_ids]
        undo = self.move(rest, trash["id"]) if rest else []
        groups: dict[str, list] = {}
        for r in perm:
            groups.setdefault(r["path"], []).append(r)
        for path, rs in groups.items():
            self.select(path, readonly=False)
            uids = [r["uid"] for r in rs]
            self.c.add_flags(uids, [imapclient.DELETED])
            if b"UIDPLUS" in self.caps:
                self.c.uid_expunge(uids)
            else:
                self.c.expunge()
            self._forget([r["id"] for r in rs])
            self._recount({rs[0]["folder_id"]})
        return undo

    def archive(self, ids: list[int]) -> list[tuple[int, int]]:
        dest = self.folder_for("archive", create_name="Archive")
        return self.move(ids, dest["id"])

    def to_special(self, ids: list[int], special: str) -> list[tuple[int, int]]:
        dest = self.folder_for(special, create_name={"junk": "Junk", "inbox": None}.get(special))
        if dest is None:
            raise ValueError(f"no {special} folder")
        return self.move(ids, dest["id"])

    # ------------------------------------------------------------------ sending
    def send(self, msg: EmailMessage, reply_to_id: int | None = None) -> None:
        a = self.acct
        host, port, tls = a["smtp_host"], a["smtp_port"], a["smtp_tls"]
        ctx = tls_context(host)
        if tls == "ssl":
            s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=60)
        else:
            s = smtplib.SMTP(host, port, timeout=60)
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
        try:
            if a["kind"] == "microsoft":
                import base64
                tok = self.app.ms_access_token(a)
                code, resp = s.docmd("AUTH", "XOAUTH2 " + base64.b64encode(
                    xoauth2(a["username"], tok).encode()).decode())
                if code != 235:
                    raise RuntimeError(f"SMTP sign-in failed: {code} {resp.decode(errors='replace')[:200]}")
            else:
                s.login(a["username"], self.app.vault.open(a["secret_enc"]))
            s.send_message(msg)
        finally:
            try:
                s.quit()
            except Exception:
                pass
        user_id = a["user_id"]
        rcpts = [x["email"] for h in ("To", "Cc", "Bcc") for x in mime.addresses(str(msg.get(h, "")))]
        self.db.many("INSERT INTO sent_addrs(user_id, addr, n) VALUES(?,?,1) ON CONFLICT(user_id, addr) "
                     "DO UPDATE SET n=n+1", [(user_id, r) for r in rcpts if r])
        if not a["saves_sent"]:
            sent = self.folder_for("sent", create_name="Sent")
            if sent:
                del msg["Bcc"]
                # the mail has gone out: from here nothing may raise a connection error, or the worker would run
                # the whole send again on a fresh connection and the mail would go out twice (seen 2026-12-15)
                for attempt in (1, 2):
                    try:
                        self.conn().append(sent["path"], msg.as_bytes(), flags=[imapclient.SEEN])
                        self.due[sent["id"]] = 0
                        break
                    except (IMAPClientAbortError, OSError) as e:
                        self._drop_connection()  # dropped while idle: once more on a fresh connection
                        if attempt == 2:
                            log.warning("couldn't save to Sent: %s", e)
                    except Exception as e:  # noqa: BLE001 - a refused append, a failed sign-in: the mail is sent anyway
                        log.warning("couldn't save to Sent: %s", e)
                        break
        else:
            sent = self.folder_for("sent")
            if sent:
                self.due[sent["id"]] = time.time() + 20
        if reply_to_id:
            try:
                self.set_flag([reply_to_id], "answered", True)
            except Exception:
                pass


class _Reconnect(Exception):
    pass


class Idler(threading.Thread):
    """Second connection that IDLEs on the Inbox and pokes the worker when something changes."""

    def __init__(self, worker: AccountWorker, path: str):
        super().__init__(name=f"idle-{worker.account_id}", daemon=True)
        self.w = worker
        self.path = path
        self.stop_flag = threading.Event()

    def stop(self) -> None:
        self.stop_flag.set()

    REIDLE = 5 * 60   # renew IDLE every 5 minutes: home routers and some servers drop silent connections

    def run(self) -> None:
        delay = 5
        while not self.stop_flag.is_set() and not self.w.stop_flag.is_set():
            c = None
            try:
                c = self.w._connect()
                c.select_folder(self.path, readonly=True)
                log.debug("idle %s: watching %s", self.w.account_id, self.path)
                if delay > 5:
                    self.w.poke("inbox")  # catch anything that arrived while we were reconnecting
                while not self.stop_flag.is_set():
                    # collect anything that arrived since the last IDLE before starting a new one
                    pending = c.noop()[1]
                    if any(isinstance(r, tuple) and len(r) > 1 and r[1] in (b"EXISTS", b"EXPUNGE") for r in pending):
                        self.w.poke("inbox")
                    try:
                        c.idle()
                    except IMAPClientError as e:
                        # an untagged EXISTS/EXPUNGE raced the IDLE command: that's a change, not a failure
                        if b"EXISTS" in str(e).encode() or b"EXPUNGE" in str(e).encode():
                            self.w.poke("inbox")
                            raise _Reconnect() from e
                        raise
                    started = time.time()
                    hit = False
                    while time.time() - started < self.REIDLE and not self.stop_flag.is_set():
                        resp = c.idle_check(timeout=20)
                        if any(isinstance(r, tuple) and len(r) > 1 and r[1] in (b"EXISTS", b"EXPUNGE", b"FETCH", b"RECENT")
                               for r in resp):
                            hit = True
                            break
                    c.idle_done()
                    delay = 5
                    if hit:
                        time.sleep(1.0)  # let a burst of arrivals settle
                        log.debug("idle %s: change in %s", self.w.account_id, self.path)
                        self.w.poke("inbox")
            except _Reconnect:
                delay = 10  # reconnect now; the poke above already asked for a sync
                try:
                    c.shutdown()  # the connection is mid-IDLE: a polite LOGOUT can hang
                except Exception:
                    pass
                c = None
            except Exception as e:  # noqa: BLE001
                log.info("idle %s: %s (reconnecting in %ss)", self.w.account_id, e, delay)
                self.stop_flag.wait(delay)
                delay = min(delay * 2, 120)
            finally:
                if c is not None:
                    try:
                        c.logout()
                    except Exception:
                        pass
