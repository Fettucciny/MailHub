"""Accounts MailHub reads through Thunderbird (MailHub-Thunderbird + MailHub-Bridge).

For accounts MailHub can't sign in to itself: Illinois only allows approved apps, and
Thunderbird is one. Thunderbird keeps the account synced; its MailHub add-on answers calls
through the bridge (`server/bridge`). `ThunderbirdWorker` gives the rest of MailHub the same
interface as an IMAP account (`AccountWorker`): folders, messages, bodies, flags, moves, sending.

Thunderbird's message ids are not stable (they change when Thunderbird restarts and when a
message moves), so the `uid` column holds Thunderbird's current id and each folder is
reconciled by Message-ID: a row whose id went stale gets its new id, not a new row.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import getaddresses

from . import mime, threads
from .imap_sync import BODY_BATCH, BODY_DAYS, INBOX_EVERY, JUNK_EVERY, MAX_BODY, OTHER_EVERY, AccountWorker
from .providers import SKIP_NAMES, SPECIAL_NAMES

log = logging.getLogger("mailhub.tb")

BRIDGE_URL = os.environ.get("MAILHUB_BRIDGE_URL", "http://172.17.0.1:8790")
TOKEN_FILE = os.environ.get("MAILHUB_BRIDGE_SECRETS", "/bridge/secrets.json")
FULL_EVERY = 1800           # re-list every folder this often even when its counts look unchanged
SPECIAL_USE = {"inbox": "inbox", "sent": "sent", "drafts": "drafts", "trash": "trash", "junk": "junk",
               "archives": "archive"}
SKIP_USE = {"outbox", "templates"}


class BridgeDown(OSError):
    """Thunderbird or the bridge isn't reachable (the worker shows the account offline and retries)."""


class BridgeError(RuntimeError):
    """The add-on answered with an error."""


def bridge_token() -> str:
    try:
        with open(TOKEN_FILE, encoding="utf-8") as fh:
            return json.load(fh)["api_token"]
    except (OSError, ValueError, KeyError) as e:
        raise BridgeDown(f"can't read the bridge's token ({type(e).__name__})") from None


class Bridge:
    """Small blocking client for the bridge's API (runs on worker threads)."""

    def __init__(self, url: str = BRIDGE_URL):
        self.url = url.rstrip("/")

    def _req(self, path: str, body: dict | None = None, timeout: float = 120) -> bytes:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if body is not None else "GET",
                                     headers={"Authorization": "Bearer " + bridge_token(),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error") or str(e)
            except Exception:
                msg = str(e)
            if e.code in (503, 504):
                raise BridgeDown(msg) from None
            raise BridgeError(msg) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise BridgeDown(f"bridge unreachable: {getattr(e, 'reason', e)}") from None

    def call(self, method: str, **params):
        return json.loads(self._req("/api/call", {"method": method, "params": params}))["result"]

    def status(self) -> dict:
        return json.loads(self._req("/api/status", timeout=20))

    def raw(self, tb_id: int) -> bytes:
        return self._req(f"/api/messages/{int(tb_id)}/raw")

    def accounts(self) -> list[dict]:
        return self.call("accounts")


def _addrs(values) -> list[dict]:
    out = []
    for name, addr in getaddresses([v for v in (values or []) if v]):
        if addr or name:
            out.append({"name": name, "email": addr.lower()})
    return out


class _Conn:
    """What AccountWorker expects from `conn()`: noop() and create_folder(name)."""

    def __init__(self, worker: "ThunderbirdWorker"):
        self.w = worker

    def noop(self) -> None:
        self.w._check_session()

    def create_folder(self, name: str) -> None:
        root = self.w.tb_account().get("rootFolderId")
        if not root:
            raise BridgeError("Thunderbird didn't report this account's root folder")
        self.w.br.call("createFolder", parentId=root, name=name)


class ThunderbirdWorker(AccountWorker):
    """An account held by Thunderbird. `acct.imap_host` is Thunderbird's account id (e.g. account3)."""

    def __init__(self, app, account_id: int):
        super().__init__(app, account_id)
        self.name = f"tb-{account_id}"
        self.br = Bridge()
        self.session = None             # bridge's "since" for the add-on connection: changes on restart
        self.tb_folders: dict[str, str] = {}   # our folder path -> Thunderbird folder id
        self.stale: set[int] = set()    # folder ids that need a full re-list
        self.full_at: dict[int, float] = {}
        self.ours: dict[int, float] = {}  # Thunderbird ids we just moved/changed: ignore their events
        self.listener: EventListener | None = None

    # ------------------------------------------------------------------ connection
    def tb_account(self) -> dict:
        tb_id = self.acct["imap_host"]
        for a in self.br.accounts():
            if a["id"] == tb_id:
                return a
        raise BridgeDown("Thunderbird no longer has this account (sign it in again at the server's "
                         "Thunderbird page)")

    def _check_session(self) -> None:
        st = self.br.status()
        if not st.get("connected"):
            raise BridgeDown("Thunderbird is not running or its MailHub add-on isn't connected")
        if st.get("since") != self.session:
            if self.session is not None:
                log.info("account %s: Thunderbird reconnected, re-listing folders", self.account_id)
            self.session = st.get("since")
            self.folders_due = 0  # Thunderbird may show folders it didn't before (new ones, changed settings)
            self.stale |= {f["id"] for f in self.db.q("SELECT id FROM folders WHERE account_id=?",
                                                      (self.account_id,))}

    def _connect(self):
        self._check_session()
        return _Conn(self)

    def conn(self):
        if self.c is None:
            self.c = self._connect()
        return self.c

    def _drop_connection(self) -> None:
        self.c = None

    def select(self, path: str, readonly: bool = True) -> dict:
        return {}

    def _start_idler(self) -> None:
        if self.listener is None or not self.listener.is_alive():
            self.listener = EventListener(self)
            self.listener.start()

    def stop(self) -> None:
        super().stop()
        if self.listener:
            self.listener.stop()

    def poke_folder(self, folder_id: int, full: bool = True) -> None:
        if full:
            self.stale.add(folder_id)
        self.due[folder_id] = 0
        self.calls.put(None)

    # ------------------------------------------------------------------ folders
    def sync_folder_list(self) -> None:
        acc = self.tb_account()
        seen, tb = set(), {}

        def walk(folders):
            for f in folders or []:
                if f.get("isVirtual"):
                    continue
                path = (f.get("path") or "").lstrip("/")
                name = f.get("name") or path
                use = set(f.get("specialUse") or [])
                if name.strip().lower() in SKIP_NAMES:
                    continue  # with everything under it (Calendar/Birthdays, Sync Issues/Conflicts)
                if use & SKIP_USE:
                    walk(f.get("subFolders"))
                    continue
                special = next((SPECIAL_USE[u] for u in use if u in SPECIAL_USE), None)
                if special is None and path.upper() == "INBOX":
                    special = "inbox"
                if special is None:
                    special = SPECIAL_NAMES.get(name.lower()) if name.lower() != "inbox" else None
                seen.add(path)
                tb[path] = f["id"]
                self.db.x("INSERT INTO folders(account_id, path, name, delim, special) VALUES(?,?,?,?,?) "
                          "ON CONFLICT(account_id, path) DO UPDATE SET name=excluded.name, delim=excluded.delim, "
                          "special=excluded.special", (self.account_id, path, name, "/", special))
                walk(f.get("subFolders"))

        walk(acc.get("folders"))
        self.tb_folders = tb
        # one folder per special role (Thunderbird may flag a role on more than one): keep the shortest path
        for role in ("inbox", "sent", "drafts", "trash", "junk", "archive"):
            rows = self.db.q("SELECT id FROM folders WHERE account_id=? AND special=? ORDER BY length(path), path",
                             (self.account_id, role))
            for r in rows[1:]:
                self.db.x("UPDATE folders SET special=NULL WHERE id=?", (r["id"],))
        self._drop_folders(seen)
        self.app.hub.publish(self.acct["user_id"], {"type": "folders", "account_id": self.account_id})

    def _tb_folder(self, path: str) -> str:
        if path not in self.tb_folders:
            self.sync_folder_list()
        try:
            return self.tb_folders[path]
        except KeyError:
            raise BridgeError(f"Thunderbird has no folder {path}") from None

    # ------------------------------------------------------------------ one folder
    def sync_folder(self, f) -> None:
        special = f["special"]
        every = INBOX_EVERY if special == "inbox" else JUNK_EVERY if special == "junk" else OTHER_EVERY
        self.due[f["id"]] = time.time() + every
        folder_id = self._tb_folder(f["path"])
        counts = self.db.one("SELECT COUNT(*) n, SUM(seen=0) u FROM messages WHERE folder_id=?", (f["id"],))
        need = (f["id"] in self.stale or f["synced_at"] is None
                or time.time() - self.full_at.get(f["id"], 0) > FULL_EVERY)
        if not need:
            info = self.br.call("folderInfo", folderId=folder_id) or {}
            need = (info.get("totalMessageCount") != counts["n"]
                    or info.get("unreadMessageCount") != (counts["u"] or 0))
        if not need:
            self.db.x("UPDATE folders SET synced_at=? WHERE id=?", (time.time(), f["id"]))
            return
        self.stale.discard(f["id"])
        self._reconcile(f, folder_id)

    def _reconcile(self, f, folder_id: str) -> None:
        first_sync = f["synced_at"] is None
        listed = self.br.call("listAll", folderId=folder_id) or []
        self.full_at[f["id"]] = time.time()
        rows = self.db.q("SELECT id, uid, msgid, seen, flagged FROM messages WHERE folder_id=?", (f["id"],))
        by_uid = {r["uid"]: r for r in rows}
        by_mid: dict[str, list] = {}
        for r in rows:
            by_mid.setdefault(r["msgid"] or "", []).append(r)
        matched: dict[int, dict] = {}     # row id -> Thunderbird header
        remap: list[tuple[int, int]] = []  # (row id, new Thunderbird id)
        new = []
        for m in listed:
            mid = f"<{m['mid']}>" if m.get("mid") else ""
            r = by_uid.get(m["id"])
            if r is not None and r["id"] not in matched and (r["msgid"] or "") == mid:
                matched[r["id"]] = m
                continue
            cands = [x for x in by_mid.get(mid, []) if x["id"] not in matched] if mid else []
            if cands:
                r = cands[0]
                matched[r["id"]] = m
                remap.append((r["id"], m["id"]))
            else:
                new.append(m)
        gone = [r["id"] for r in rows if r["id"] not in matched]
        changed = bool(gone or remap or new)
        if gone:
            self._forget(gone)
        if remap:
            # two steps: Thunderbird may have handed an old id to another message
            with self.db.tx() as cx:
                cx.executemany("UPDATE messages SET uid=? WHERE id=?", [(-rid, rid) for rid, _ in remap])
                cx.executemany("UPDATE messages SET uid=? WHERE id=?", [(tid, rid) for rid, tid in remap])
        flags = []
        rows_by_id = {r["id"]: r for r in rows}
        for rid, m in matched.items():
            r = rows_by_id[rid]
            s, fg = int(bool(m.get("read"))), int(bool(m.get("flagged")))
            if (r["seen"], r["flagged"]) != (s, fg):
                flags.append((s, fg, rid))
        if flags:
            self.db.many("UPDATE messages SET seen=?, flagged=? WHERE id=?", flags)
            changed = True
        new_ids = []
        new.sort(key=lambda m: m.get("date") or 0, reverse=True)
        for i in range(0, len(new), 500):
            new_ids += self._insert(f, new[i:i + 500], notify=not first_sync)
            self._run_calls()
        n = self.db.one("SELECT COUNT(*) n, SUM(seen=0) u FROM messages WHERE folder_id=?", (f["id"],))
        self.db.x("UPDATE folders SET total=?, unread=?, synced_at=? WHERE id=?",
                  (n["n"], n["u"] or 0, time.time(), f["id"]))
        if changed or first_sync:
            self._publish_folder(f, self.acct)
        if new_ids and f["special"] == "sent":
            self._learn_sent(new_ids, self.acct["user_id"])

    def _insert(self, f, items: list[dict], notify: bool) -> list[int]:
        rows = []
        now = time.time()
        for m in items:
            frm = _addrs([m.get("author")])
            date = (m.get("date") or 0) / 1000 or now
            rows.append((f["id"], self.account_id, m["id"], f"<{m['mid']}>" if m.get("mid") else "",
                         (m.get("subject") or "").replace("\r", "").replace("\n", " ").strip(),
                         frm[0]["name"] if frm else "", frm[0]["email"] if frm else "",
                         json.dumps(_addrs(m.get("to")), ensure_ascii=False),
                         json.dumps(_addrs(m.get("cc")), ensure_ascii=False),
                         "", "", date, m.get("size") or 0, int(bool(m.get("read"))), int(bool(m.get("flagged"))),
                         0, 0, 0, 0, now))
        ids = []
        with self.db.tx() as cx:
            for r in rows:
                cur = cx.execute(
                    "INSERT OR IGNORE INTO messages(folder_id, account_id, uid, msgid, subject, from_name, from_addr, "
                    "to_json, cc_json, reply_to, refs, date, size, seen, flagged, answered, has_att, list_unsub, "
                    "auth_pass, added) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
                if cur.rowcount:
                    ids.append(cur.lastrowid)
                    cx.execute("INSERT INTO msg_fts(rowid, subject, sender, body) VALUES(?,?,?,?)",
                               (cur.lastrowid, r[4], f"{r[5]} {r[6]}", ""))
            threads.assign(cx, ids)
        if notify and f["special"] == "inbox" and ids:
            self.pending_new += ids
        return ids

    # ------------------------------------------------------------------ bodies
    def _fetch_raw(self, row) -> bytes:
        """Message source by its row (uid = Thunderbird id); re-lists the folder once if the id went stale."""
        try:
            return self.br.raw(row["uid"])
        except BridgeError:
            f = self.db.one("SELECT * FROM folders WHERE id=?", (row["folder_id"],))
            if f is None or time.time() - self.full_at.get(f["id"], 0) < 30:
                raise  # just re-listed: the id isn't stale, Thunderbird can't give this message
            self._reconcile(f, self._tb_folder(f["path"]))
            fresh = self.db.one("SELECT uid FROM messages WHERE id=?", (row["id"],))
            if fresh is None:
                raise KeyError("message no longer in Thunderbird") from None
            return self.br.raw(fresh["uid"])

    def _store_body(self, msg_id: int, raw: bytes) -> dict | None:
        # Thunderbird's list has no Reply-To, References, List-Unsubscribe or authentication results:
        # take them from the full message now that we have it
        try:
            h = mime.parse_headers(raw.split(b"\r\n\r\n", 1)[0] if b"\r\n\r\n" in raw else raw.split(b"\n\n", 1)[0])
            self.db.x("UPDATE messages SET reply_to=?, refs=?, list_unsub=?, auth_pass=? WHERE id=?",
                      (h["reply_to"], h["refs"][:2000], h["list_unsub"], h["auth_pass"], msg_id))
            with self.db.tx() as cx:
                threads.assign(cx, [msg_id])
        except Exception:
            pass
        return super()._store_body(msg_id, raw)

    def cache_bodies(self) -> None:
        since = time.time() - BODY_DAYS * 86400
        rows = self.db.q(
            "SELECT m.id, m.uid, m.folder_id FROM messages m JOIN folders f ON f.id=m.folder_id "
            "WHERE m.account_id=? AND m.body_cached=0 AND m.date>? AND m.size<? "
            "AND f.special IS NOT 'trash' ORDER BY m.date DESC LIMIT ?",
            (self.account_id, since, MAX_BODY, BODY_BATCH))
        done = []
        for r in rows:
            try:
                raw = self._fetch_raw(r)
            except (BridgeError, KeyError) as e:
                log.debug("account %s: no body for %s: %s", self.account_id, r["id"], e)
                self.db.x("UPDATE messages SET body_cached=2 WHERE id=?", (r["id"],))
                continue
            done.append(self._store_body(r["id"], raw))
            self._run_calls()
        done = [d for d in done if d]
        if done:
            self.app.spam.after_bodies(self, done)

    def raw(self, msg_id: int) -> bytes:
        path = self.app.cache_path(self.account_id, msg_id)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
        r = self.db.one("SELECT id, uid, folder_id FROM messages WHERE id=?", (msg_id,))
        if r is None:
            raise KeyError("message not found")
        raw = self._fetch_raw(r)
        self._store_body(msg_id, raw)
        return raw

    # ------------------------------------------------------------------ actions
    def _mark_ours(self, tb_ids) -> None:
        t = time.time()
        for k in [k for k, v in self.ours.items() if t - v > 60]:
            del self.ours[k]
        for i in tb_ids:
            self.ours[int(i)] = t

    def _with_fresh_ids(self, rows, fn):
        """Runs fn(rows); if Thunderbird no longer knows an id, re-lists those folders and runs it once more."""
        try:
            return fn(rows)
        except BridgeError as e:
            fids = {r["folder_id"] for r in rows}
            if all(time.time() - self.full_at.get(fid, 0) < 30 for fid in fids):
                raise
            log.info("account %s: %s; re-listing and retrying", self.account_id, e)
            for fid in fids:
                f = self.db.one("SELECT * FROM folders WHERE id=?", (fid,))
                if f:
                    self._reconcile(f, self._tb_folder(f["path"]))
            rows = self._rows([r["id"] for r in rows])
            return fn(rows)

    def set_flag(self, ids: list[int], flag: str, on: bool) -> None:
        rows = self._rows(ids)
        if not rows:
            return
        if flag in ("seen", "flagged"):
            prop = {"seen": "read", "flagged": "flagged"}[flag]

            def go(rs):
                self._mark_ours(r["uid"] for r in rs)
                self.br.call("update", ids=[r["uid"] for r in rs], props={prop: bool(on)})
            self._with_fresh_ids(rows, go)
        # "answered": Thunderbird sets it itself when it sends a reply; keep our copy in step
        self.db.many(f"UPDATE messages SET {flag}=? WHERE id=?", [(int(on), r["id"]) for r in rows])
        self._recount({r["folder_id"] for r in rows})

    def move(self, ids: list[int], dest_folder_id: int) -> list[tuple[int, int]]:
        dest = self.db.one("SELECT * FROM folders WHERE id=? AND account_id=?", (dest_folder_id, self.account_id))
        if dest is None:
            raise ValueError("folder not found")
        rows = [r for r in self._rows(ids) if r["folder_id"] != dest_folder_id]
        if not rows:
            return []
        dest_tb = self._tb_folder(dest["path"])

        def go(rs):
            self._mark_ours(r["uid"] for r in rs)
            return self.br.call("moveIds", ids=[r["uid"] for r in rs], folderId=dest_tb) or {}
        mapping = self._with_fresh_ids(rows, go)
        undo = []
        with self.db.tx() as cx:
            for r in rows:
                new = mapping.get(str(r["uid"]))
                # without a new id yet, park the row with a placeholder: the next re-list matches it by Message-ID
                cx.execute("UPDATE messages SET folder_id=?, uid=? WHERE id=?",
                           (dest_folder_id, int(new) if new is not None else -r["id"], r["id"]))
                undo.append((r["id"], r["folder_id"]))
        self._mark_ours(mapping.values())
        # Thunderbird replaces moved messages' ids once the server confirms: re-list the destination soon
        self.stale.add(dest_folder_id)
        self.due[dest_folder_id] = time.time() + 20
        self._recount({r["folder_id"] for r in rows} | {dest_folder_id})
        return undo

    def delete(self, ids: list[int], permanently: bool = False) -> list[tuple[int, int]]:
        rows = self._rows(ids)
        trash = self.folder_for("trash")
        perm = [r for r in rows if permanently or trash is None or r["folder_id"] == trash["id"]]
        perm_ids = {r["id"] for r in perm}
        rest = [r["id"] for r in rows if r["id"] not in perm_ids]
        undo = self.move(rest, trash["id"]) if rest else []
        if perm:
            def go(rs):
                self._mark_ours(r["uid"] for r in rs)
                self.br.call("delete", ids=[r["uid"] for r in rs], permanently=True)
            self._with_fresh_ids(perm, go)
            self._forget([r["id"] for r in perm])
            self._recount({r["folder_id"] for r in perm})
        return undo

    # ------------------------------------------------------------------ sending
    def send(self, msg: EmailMessage, reply_to_id: int | None = None) -> None:
        acc = self.tb_account()
        a = self.acct
        ident = next((i for i in acc.get("identities") or [] if (i.get("email") or "").lower() == a["email"].lower()),
                     (acc.get("identities") or [None])[0])
        if not ident:
            raise RuntimeError("Thunderbird has no sending identity for this account")
        html_part = msg.get_body(preferencelist=("html",))
        text_part = msg.get_body(preferencelist=("plain",))
        details = {"identityId": ident["id"], "subject": str(msg.get("Subject", "")),
                   "to": [str(x) for x in msg.get_all("To", [])],
                   "cc": [str(x) for x in msg.get_all("Cc", [])],
                   "bcc": [str(x) for x in msg.get_all("Bcc", [])]}
        if html_part is not None:
            body = html_part.get_content()
            # inline images: Thunderbird's composer embeds data: images as parts of the sent message
            for part in msg.walk():
                cid = (part.get("Content-ID") or "").strip("<>")
                if cid and not part.is_multipart() and f"cid:{cid}" in body:
                    data = base64.b64encode(part.get_payload(decode=True) or b"").decode()
                    body = body.replace(f"cid:{cid}", f"data:{part.get_content_type()};base64,{data}")
            details.update(body=body, isPlainText=False)
        else:
            details.update(plainTextBody=text_part.get_content() if text_part is not None else "", isPlainText=True)
        attachments = []
        for part in msg.iter_attachments():
            if part.get("Content-ID") and part.get_content_disposition() != "attachment":
                continue
            attachments.append({"name": part.get_filename() or "attachment", "type": part.get_content_type(),
                                "base64": base64.b64encode(part.get_payload(decode=True) or b"").decode()})
        params = {"mode": "new", "details": details, "attachments": attachments}
        if reply_to_id:
            r = self.db.one("SELECT id, uid, folder_id FROM messages WHERE id=? AND account_id=?",
                            (reply_to_id, self.account_id))
            if r and r["uid"] > 0:
                # a reply composed from the original keeps the thread (In-Reply-To, References) and marks it answered
                params.update(mode="reply", messageId=r["uid"], type="replyToAll")
        try:
            self.br.call("send", **params)
        except BridgeError as e:
            raise RuntimeError(f"Thunderbird couldn't send: {e}") from None
        except BridgeDown as e:
            # not an OSError here: the worker retries OSErrors once, and a send that timed out may still go out
            raise RuntimeError(f"Thunderbird didn't confirm sending ({e}). Check Sent before trying again.") from None
        rcpts = [x["email"] for h in ("To", "Cc", "Bcc") for x in mime.addresses(str(msg.get(h, "")))]
        self.db.many("INSERT INTO sent_addrs(user_id, addr, n) VALUES(?,?,1) ON CONFLICT(user_id, addr) "
                     "DO UPDATE SET n=n+1", [(a["user_id"], x) for x in rcpts if x])
        sent = self.folder_for("sent")
        if sent:
            self.poke_folder(sent["id"])
        if reply_to_id:
            self.db.x("UPDATE messages SET answered=1 WHERE id=?", (reply_to_id,))


class EventListener(threading.Thread):
    """Follows the bridge's event stream and pokes the worker: new mail, flag changes, moves."""

    def __init__(self, worker: ThunderbirdWorker):
        super().__init__(name=f"tb-events-{worker.account_id}", daemon=True)
        self.w = worker
        self.stop_flag = threading.Event()

    def stop(self) -> None:
        self.stop_flag.set()

    def run(self) -> None:
        while not self.stop_flag.is_set() and not self.w.stop_flag.is_set():
            try:
                asyncio.run(self._listen())
            except Exception as e:  # noqa: BLE001
                log.debug("tb events %s: %s", self.w.account_id, e)
            self.stop_flag.wait(10)

    async def _listen(self) -> None:
        import aiohttp
        url = self.w.br.url + "/api/events"
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url, headers={"Authorization": "Bearer " + bridge_token()},
                                    heartbeat=30) as ws:
                async for msg in ws:
                    if self.stop_flag.is_set():
                        return
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    try:
                        self._handle(json.loads(msg.data))
                    except Exception as e:  # noqa: BLE001
                        log.debug("tb event: %s", e)

    def _folder_row(self, tb_folder: dict | None):
        if not tb_folder:
            return None
        path = (tb_folder.get("path") or "").lstrip("/")
        return self.w.db.one("SELECT id FROM folders WHERE account_id=? AND path=?", (self.w.account_id, path))

    def _handle(self, ev: dict) -> None:
        w, kind, data = self.w, ev.get("event"), ev.get("data") or {}
        tb_account = w.acct["imap_host"]
        if kind == "thunderbird":
            if data.get("connected"):
                w.c = None  # next loop re-checks the session and re-lists
                w.calls.put(None)
            return
        if kind == "newMail":
            f = data.get("folder") or {}
            if f.get("accountId") == tb_account:
                row = self._folder_row(f)
                if row:
                    w.poke_folder(row["id"])
            return
        if kind == "updated":
            m = data.get("message") or {}
            if m.get("accountId") != tb_account or m.get("id") in w.ours:
                return
            ch = data.get("changed") or {}
            sets = {k: int(bool(ch[v])) for k, v in (("seen", "read"), ("flagged", "flagged")) if v in ch}
            if sets:
                cols = ", ".join(f"{k}=?" for k in sets)
                row = w.db.one("SELECT id, folder_id FROM messages WHERE account_id=? AND uid=?",
                               (w.account_id, m.get("id")))
                if row:
                    w.db.x(f"UPDATE messages SET {cols} WHERE id=?", (*sets.values(), row["id"]))
                    w.call(w._recount, {row["folder_id"]})
            return
        if kind in ("moved", "deleted"):
            msgs = (data.get("from") or []) + (data.get("to") or []) + (data.get("messages") or [])
            mine = [m for m in msgs if m.get("accountId") == tb_account and m.get("id") not in w.ours]
            folders = set()
            for m in mine:
                row = w.db.one("SELECT folder_id FROM messages WHERE account_id=? AND uid=?",
                               (w.account_id, m.get("id")))
                if row:
                    folders.add(row["folder_id"])
            for m in (data.get("to") or []):
                if m.get("accountId") == tb_account and m.get("id") not in w.ours and m.get("folderId"):
                    path = m["folderId"].split("://", 1)[-1] if "://" in m["folderId"] else None
                    r = w.db.one("SELECT id FROM folders WHERE account_id=? AND path=?", (w.account_id, path)) if path else None
                    if r:
                        folders.add(r["id"])
            for fid in folders:
                w.poke_folder(fid)
