"""A read/flag change the mail server refuses for now ("[THROTTLED]") is kept and sent again. Made-up server, no real mail.

    docker exec -i MailHub-Test python - < tools/flag_retry_test.py
"""
import sys
import tempfile
import time
import types

sys.path.insert(0, "/app")
from imapclient.exceptions import IMAPClientError  # noqa: E402
from mailhub import imap_sync  # noqa: E402
from mailhub.db import DB  # noqa: E402


class Server:
    def __init__(self):
        self.flags, self.refuse, self.stores = {7: set()}, 0, 0

    def select_folder(self, path, readonly=True):
        return {b"UIDVALIDITY": 1, b"EXISTS": 1}

    def add_flags(self, uids, fl):
        self.stores += 1
        if self.refuse:
            self.refuse -= 1
            raise IMAPClientError("store failed: System Error (Failure) [THROTTLED]")
        for u in uids:
            self.flags[u] |= set(fl)

    def search(self, _):
        return list(self.flags)

    def fetch(self, uids, _):
        return {u: {b"FLAGS": tuple(self.flags[u])} for u in uids}


db = DB(tempfile.mkdtemp() + "/t.db")
db.x("PRAGMA foreign_keys=OFF")


def insert(table, **vals):
    """A row with the given values; other required columns get a filler."""
    for c in db.q(f"PRAGMA table_info({table})"):
        if c["notnull"] and c["dflt_value"] is None and not c["pk"] and c["name"] not in vals:
            vals[c["name"]] = 1
    db.x(f"INSERT INTO {table}({','.join(vals)}) VALUES({','.join('?' * len(vals))})", tuple(vals.values()))


insert("accounts", id=1, user_id=1, email="a@test.local")
insert("folders", id=1, account_id=1, path="INBOX", special="inbox", uidvalidity=1, synced_at=1.0, total=1, unread=1)
insert("messages", id=1, account_id=1, folder_id=1, uid=7, msgid="<x>", seen=0)
app = types.SimpleNamespace(db=db, hub=types.SimpleNamespace(publish=lambda *a: None))
w = imap_sync.AccountWorker(app, 1)
w._publish_folder = lambda *a: None
w.c = srv = Server()
seen = lambda: db.one("SELECT seen FROM messages WHERE id=1")["seen"]  # noqa: E731
sync = lambda: w.sync_folder(db.one("SELECT * FROM folders WHERE id=1"))  # noqa: E731
due = lambda: [r.__setitem__(2, time.time()) for r in w.flag_retry.values()]  # noqa: E731
bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name)


srv.refuse = 2
w.set_flag([1], "seen", True)
check("refused: still shown as read", seen() == 1 and not srv.flags[7])
sync()
check("a sync meanwhile doesn't make it unread again", seen() == 1)
w._retry_flags()
check("not sent again before its time", srv.stores == 1)
due(); w._retry_flags()
check("refused twice: still waiting", len(w.flag_retry) == 1 and seen() == 1)
due(); w._retry_flags()
check("taken in the end", srv.flags[7] and not w.flag_retry and seen() == 1)
srv.flags[7] = set()
sync()
check("unread set elsewhere still comes through", seen() == 0)
srv.refuse = 99
w.set_flag([1], "seen", True)
for _ in imap_sync.FLAG_RETRY:
    due(); w._retry_flags()
sync()
check("given up after the last try: shows what the server has", not w.flag_retry and seen() == 0)
print("OK" if not bad else f"{bad} failed")
