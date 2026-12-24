"""SQLite storage. One connection shared by all threads behind a lock (WAL mode)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE, display TEXT NOT NULL,
  pw_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, spam_mode TEXT NOT NULL DEFAULT 'auto',
  created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created REAL NOT NULL, last_seen REAL NOT NULL, agent TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, preset TEXT NOT NULL, email TEXT NOT NULL, name TEXT NOT NULL,
  imap_host TEXT, imap_port INTEGER, smtp_host TEXT, smtp_port INTEGER, smtp_tls TEXT,
  username TEXT, secret_enc TEXT, saves_sent INTEGER NOT NULL DEFAULT 1, archive_folder TEXT,
  status TEXT NOT NULL DEFAULT 'new', error TEXT, created REAL NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  path TEXT NOT NULL, name TEXT NOT NULL, delim TEXT, special TEXT, uidvalidity INTEGER,
  total INTEGER DEFAULT 0, unread INTEGER DEFAULT 0, synced_at REAL, UNIQUE(account_id, path));
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL, uid INTEGER NOT NULL, msgid TEXT, subject TEXT, from_name TEXT,
  from_addr TEXT, to_json TEXT, cc_json TEXT, reply_to TEXT, refs TEXT, date REAL, size INTEGER,
  seen INTEGER DEFAULT 0, flagged INTEGER DEFAULT 0, answered INTEGER DEFAULT 0, has_att INTEGER DEFAULT 0,
  snippet TEXT, list_unsub INTEGER DEFAULT 0, auth_pass INTEGER DEFAULT 0, body_cached INTEGER DEFAULT 0,
  spam_p REAL, spam_checked INTEGER DEFAULT 0, spam_note TEXT, added REAL,
  UNIQUE(folder_id, uid));
CREATE INDEX IF NOT EXISTS msg_folder_date ON messages(folder_id, date DESC, id DESC);
CREATE INDEX IF NOT EXISTS msg_account_from ON messages(account_id, from_addr);
CREATE INDEX IF NOT EXISTS msg_msgid ON messages(msgid);
CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(subject, sender, body, tokenize='trigram');
CREATE TABLE IF NOT EXISTS embeddings (message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, vec BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS labels (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  from_addr TEXT, label INTEGER NOT NULL, vec BLOB, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS labels_user ON labels(user_id, from_addr);
CREATE TABLE IF NOT EXISTS sent_addrs (user_id INTEGER NOT NULL, addr TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(user_id, addr));
CREATE TABLE IF NOT EXISTS spam_log (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, message_id INTEGER, action TEXT NOT NULL,
  reason TEXT, p REAL, subject TEXT, from_addr TEXT, from_folder INTEGER, to_folder INTEGER,
  ts REAL NOT NULL, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS verdicts (
  account_id INTEGER NOT NULL, msgid TEXT NOT NULL, user_id INTEGER NOT NULL, message_id INTEGER,
  subject TEXT, from_addr TEXT, date REAL, provider TEXT, verdict TEXT, kind TEXT, confidence REAL,
  source TEXT, reason TEXT, facts TEXT, feedback TEXT, ts REAL, PRIMARY KEY(account_id, msgid));
CREATE INDEX IF NOT EXISTS verdicts_user ON verdicts(user_id, date DESC);
CREATE TABLE IF NOT EXISTS undo (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, payload TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS user_calendar (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, server TEXT NOT NULL, username TEXT NOT NULL,
  secret_enc TEXT NOT NULL, cal_url TEXT, cal_name TEXT, auto INTEGER NOT NULL DEFAULT 1, enabled_at REAL);
CREATE TABLE IF NOT EXISTS cal_events (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, message_id INTEGER, key TEXT NOT NULL, source TEXT, kind TEXT,
  title TEXT, start REAL, end REAL, all_day INTEGER, location TEXT, href TEXT, status TEXT NOT NULL, error TEXT,
  created REAL, updated REAL, UNIQUE(user_id, key));
CREATE TABLE IF NOT EXISTS cal_seen (message_id INTEGER PRIMARY KEY, ts REAL, result TEXT);
CREATE TABLE IF NOT EXISTS cal_feedback (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, event_id INTEGER, message_id INTEGER, from_addr TEXT,
  personal INTEGER, kind TEXT, title TEXT, subject TEXT, vec BLOB, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS cal_feedback_user ON cal_feedback(user_id);
CREATE TABLE IF NOT EXISTS push_devices (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, environment TEXT NOT NULL, session TEXT,
  created REAL NOT NULL, last_ok REAL);
CREATE TABLE IF NOT EXISTS screening_reviewed (
  user_id INTEGER NOT NULL, key TEXT NOT NULL, action TEXT NOT NULL, ts REAL NOT NULL, PRIMARY KEY(user_id, key));
"""


class DB:
    def __init__(self, path: str):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            # columns added after the first release
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
            for col, decl in (("risk", "INTEGER"), ("risk_note", "TEXT"), ("llm_review", "TEXT"),
                              ("urgent", "INTEGER"), ("urgent_note", "TEXT"), ("thread_key", "TEXT")):
                if col not in have:
                    self.conn.execute(f"ALTER TABLE messages ADD COLUMN {col} {decl}")
            self.conn.execute("CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread_key)")
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(accounts)")}
            if "signature" not in have:
                self.conn.execute("ALTER TABLE accounts ADD COLUMN signature TEXT")
            # spam_log rows name the mail by Message-ID too: a mail a provider moves back gets a new row (and row
            # ids get reused), so the row id alone can point at another mail later
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(spam_log)")}
            if "msgid" not in have:
                self.conn.execute("ALTER TABLE spam_log ADD COLUMN account_id INTEGER")
                self.conn.execute("ALTER TABLE spam_log ADD COLUMN msgid TEXT")
                # earlier entries: the row still holds that mail only if the subject matches
                self.conn.execute(
                    "UPDATE spam_log SET account_id=(SELECT m.account_id FROM messages m WHERE m.id=spam_log.message_id "
                    "AND m.subject IS spam_log.subject), msgid=(SELECT m.msgid FROM messages m WHERE "
                    "m.id=spam_log.message_id AND m.subject IS spam_log.subject)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS spam_log_msgid ON spam_log(account_id, msgid)")
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(cal_events)")}
            for col, decl in (("ics", "TEXT"), ("alert", "INTEGER"), ("details", "TEXT"), ("prev", "TEXT")):
                if col not in have:
                    self.conn.execute(f"ALTER TABLE cal_events ADD COLUMN {col} {decl}")

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def x(self, sql: str, args=()) -> int:
        """Execute; returns lastrowid (inserts) or rowcount."""
        with self.lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def many(self, sql: str, rows) -> None:
        with self.lock:
            self.conn.executemany(sql, rows)

    @contextmanager
    def tx(self):
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    # settings
    def get_setting(self, key: str, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        self.x("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))

    def delete_message_rows(self, ids: list[int]) -> None:
        if not ids:
            return
        with self.tx() as c:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                marks = ",".join("?" * len(chunk))
                c.execute(f"DELETE FROM msg_fts WHERE rowid IN ({marks})", chunk)
                c.execute(f"DELETE FROM messages WHERE id IN ({marks})", chunk)


def now() -> float:
    return time.time()
