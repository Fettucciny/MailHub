"""Conversations: which messages belong together, by their Message-ID, References and In-Reply-To headers.

Every message row carries `thread_key`: the Message-ID the conversation started with (or "row:<id>" for a mail without
one). Subjects are never compared: "Invoice" or "Hello" from two people is not one conversation.
"""
from __future__ import annotations

import re

_ID = re.compile(r"<[^<>\s]+>")
HIDDEN = ("trash", "junk", "drafts")      # never part of a conversation, unless opened from there


def assign(cx, ids: list[int]) -> None:
    """Sets the thread of new rows (oldest first). `cx` is an open transaction (DB.tx)."""
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    rows = cx.execute(f"SELECT m.id, m.msgid, m.refs, a.user_id FROM messages m JOIN accounts a ON a.id=m.account_id "
                      f"WHERE m.id IN ({marks}) ORDER BY m.date, m.id", ids).fetchall()
    for r in rows:
        refs = _ID.findall(r["refs"] or "")
        key = None
        # the nearest known ancestor's conversation, else the first message this one refers to
        for ref in reversed(refs):
            p = cx.execute("SELECT m.thread_key FROM messages m JOIN accounts a ON a.id=m.account_id WHERE m.msgid=? AND "
                           "a.user_id=? AND m.id<>? AND m.thread_key IS NOT NULL LIMIT 1", (ref, r["user_id"], r["id"])).fetchone()
            if p:
                key = p["thread_key"]
                break
        key = key or (refs[0] if refs else None) or r["msgid"] or f"row:{r['id']}"
        cx.execute("UPDATE messages SET thread_key=? WHERE id=?", (key, r["id"]))
        if r["msgid"] and r["msgid"] != key:
            # replies that arrived first took this message for the start of the conversation
            cx.execute("UPDATE messages SET thread_key=? WHERE thread_key=? AND account_id IN "
                       "(SELECT id FROM accounts WHERE user_id=?)", (key, r["msgid"], r["user_id"]))


def backfill(db, batch: int = 2000) -> int:
    """Threads of the mail that was here before conversations were (once, at start)."""
    n = 0
    while True:
        ids = [r["id"] for r in db.q("SELECT id FROM messages WHERE thread_key IS NULL ORDER BY date, id LIMIT ?", (batch,))]
        if not ids:
            return n
        with db.tx() as cx:
            for i in range(0, len(ids), 500):
                assign(cx, ids[i:i + 500])
        n += len(ids)


def page(db, user_id: int, where: str, args: list, limit: int, before: tuple[float, int] | None) -> list[dict]:
    """The newest `limit` conversations of a view: [{id: newest message in the view, ids, count, unread, people}]."""
    base = (f"FROM messages m JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id "
            f"WHERE a.user_id=? AND {where}")
    rows, seen, at = [], set(), before
    while len(rows) < limit:   # newest first, a chunk at a time: grouping a 30,000-mail Inbox each time is slow
        cond, extra = ("AND (m.date < ? OR (m.date = ? AND m.id < ?))", (at[0], at[0], at[1])) if at else ("", ())
        chunk = db.q(f"SELECT m.id, m.date d, COALESCE(m.thread_key, 'row:' || m.id) k {base} {cond} "
                     f"ORDER BY m.date DESC, m.id DESC LIMIT 300", (user_id, *args, *extra))
        if not chunk:
            break
        new = {r["k"] for r in chunk} - seen
        earlier = set()   # conversations with newer mail in this view were on an earlier page
        if before and new:
            marks = ",".join("?" * len(new))
            earlier = {r["k"] for r in db.q(f"SELECT DISTINCT m.thread_key k {base} AND m.thread_key IN ({marks}) AND "
                                            f"(m.date > ? OR (m.date = ? AND m.id >= ?))",
                                            (user_id, *args, *new, before[0], before[0], before[1]))}
        for r in chunk:
            if r["k"] not in seen:
                seen.add(r["k"])
                if r["k"] not in earlier and len(rows) < limit:
                    rows.append(r)
        at = (chunk[-1]["d"], chunk[-1]["id"])
    keys = [r["k"] for r in rows if r["k"]]
    here: dict[str, list] = {}
    every: dict[str, dict] = {}
    for i in range(0, len(keys), 400):
        chunk = keys[i:i + 400]
        marks = ",".join("?" * len(chunk))
        for m in db.q(f"SELECT m.id, m.thread_key k, m.seen, m.flagged FROM messages m JOIN folders f ON f.id=m.folder_id "
                      f"JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND {where} AND m.thread_key IN ({marks})",
                      (user_id, *args, *chunk)):
            here.setdefault(m["k"], []).append(m)
        for m in db.q(f"SELECT m.id, m.thread_key k, m.msgid, m.from_name, m.from_addr, m.date, f.special FROM messages m "
                      f"JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND "
                      f"m.thread_key IN ({marks}) AND COALESCE(f.special,'') NOT IN ('trash','junk','drafts') ORDER BY m.date",
                      (user_id, *chunk)):
            t = every.setdefault(m["k"], {})
            t.setdefault(m["msgid"] or f"row:{m['id']}", m)
    mine = {r["email"].lower() for r in db.q("SELECT email FROM accounts WHERE user_id=?", (user_id,))}
    out = []
    for r in rows:
        inview = here.get(r["k"], [])
        people = []
        for m in every.get(r["k"], {}).values():
            who = "Me" if (m["from_addr"] or "").lower() in mine else (m["from_name"] or m["from_addr"] or "")
            if who and who not in people:
                people.append(who)
        out.append({"id": r["id"], "ids": [m["id"] for m in inview] or [r["id"]],
                    "count": max(1, len(every.get(r["k"], {}))), "unread": sum(1 for m in inview if not m["seen"]),
                    "flagged": any(m["flagged"] for m in inview), "people": people[:6]})
    return out


def members(db, user_id: int, row) -> list:
    """Every message of the conversation `row` is in, oldest first, one copy of each. Mail in Trash or Junk stays out,
    except the message that was opened."""
    if not row["thread_key"]:
        return [row["id"]]
    found: dict[str, tuple] = {}
    for m in db.q("SELECT m.id, m.msgid, m.date, f.special FROM messages m JOIN folders f ON f.id=m.folder_id "
                  "JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND m.thread_key=? ORDER BY m.date, m.id",
                  (user_id, row["thread_key"])):
        if m["special"] in HIDDEN and m["id"] != row["id"]:
            continue
        # the copy to show: the opened one, then the Inbox's, then any but Sent
        rank = 0 if m["id"] == row["id"] else 1 if m["special"] == "inbox" else 3 if m["special"] == "sent" else 2
        key = m["msgid"] or f"row:{m['id']}"
        if key not in found or rank < found[key][0]:
            found[key] = (rank, m["date"] or 0, m["id"])
    return [i for _, _, i in sorted(found.values(), key=lambda x: (x[1], x[2]))]
