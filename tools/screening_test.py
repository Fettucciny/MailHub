"""Screening checks against the TEST instance (made-up mail in GreenMail only).

    bash tools/test_reset.sh && python tools/api_test.py && python tools/screening_test.py

Seeds one spam decision (a mail "rescued" from Junk) and one calendar decision straight into the test database,
then lists them through /api/screening, keeps, reopens and reverts them, and checks the mail went back to Junk and
the event became "not relevant". Bob must not see or touch alice's items.
"""
import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.50.10:8795"
SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/deskwidget_unraid"), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
       "-o", "UserKnownHostsFile=" + os.path.expanduser("~/.ssh/deskwidget_known_hosts"), "root@192.168.50.10"]
results = []


def ssh(cmd: str, stdin: bytes | None = None) -> str:
    p = subprocess.run(SSH + [cmd], input=stdin, capture_output=True, timeout=300, creationflags=0x08000000)
    return (p.stdout + p.stderr).decode(errors="replace")


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method,
                                   headers={"X-MailHub": "1", "Content-Type": "application/json"})
        try:
            with self.op.open(r, timeout=120) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b)
            except ValueError:
                return e.code, b


def check(name, ok, info=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""), flush=True)


a, b = Client(), Client()
a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
b.req("POST", "/api/login", {"username": "bob", "password": "bob-mailhub-1"})

inbox = a.req("GET", "/api/messages?folder=inbox&limit=50")[1]["messages"]
mail = inbox[0]
folders = a.req("GET", "/api/folders")[1]
junk = next(f for acc in folders if acc["id"] == mail["account_id"] for f in acc["folders"] if f["special"] == "junk")

seed = f"""
import sqlite3, time
c = sqlite3.connect('/data/mailhub.db')
uid = c.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
m = c.execute("SELECT * FROM messages WHERE id=?", ({mail['id']},)).fetchone()
cur = c.execute("INSERT INTO spam_log(user_id, message_id, action, reason, p, subject, from_addr, from_folder, to_folder, ts, "
                "account_id, msgid) SELECT ?, id, 'rescue', 'test: the Assistant judged it wanted', 0.9, subject, from_addr, ?, "
                "folder_id, ?, account_id, msgid FROM messages WHERE id=?", (uid, {junk['id']}, time.time(), {mail['id']}))
sid = cur.lastrowid
cur = c.execute("INSERT INTO cal_events(user_id, message_id, key, source, kind, title, start, end, all_day, status, created, "
                "updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (uid, {mail['id']}, 'screening-test', 'read', 'meeting',
                'Screening test meeting', time.time() + 86400, time.time() + 90000, 0, 'added', time.time(), time.time()))
c.commit()
print(sid, cur.lastrowid)
"""
out = ssh("docker exec -i MailHub-Test python -", seed.encode()).split()
check("seeded", len(out) == 2 and all(x.isdigit() for x in out), out)
spam_key, cal_key = f"spam:{out[0]}", f"cal:{out[1]}"

st, r = a.req("GET", "/api/screening")
keys = {x["key"]: x for x in r.get("items", [])} if st == 200 else {}
check("list has both decisions", spam_key in keys and cal_key in keys, r)
check("both open", keys.get(spam_key, {}).get("state") == "open" and keys.get(cal_key, {}).get("state") == "open")
check("open count", r.get("open", 0) >= 2, r.get("open"))
check("bob sees none of them", not {x["key"] for x in b.req("GET", "/api/screening")[1]["items"]} & {spam_key, cal_key})
check("bob can't keep alice's item", b.req("POST", "/api/screening/keep", {"key": cal_key})[0] == 404)

a.req("POST", "/api/screening/keep", {"key": cal_key})
state = lambda k: {x["key"]: x for x in a.req("GET", "/api/screening")[1]["items"]}[k]["state"]  # noqa: E731
check("keep", state(cal_key) == "kept")
a.req("POST", "/api/screening/reopen", {"key": cal_key})
check("reopen after keep", state(cal_key) == "open")

st, r = a.req("POST", "/api/screening/revert", {"key": cal_key})
check("revert calendar = not relevant", st == 200 and state(cal_key) == "reverted", (st, r))
a.req("POST", "/api/screening/reopen", {"key": cal_key})
check("reopen a reverted event puts it back", state(cal_key) == "open")

st, r = a.req("POST", "/api/screening/revert", {"key": spam_key})
check("revert spam rescue", st == 200 and state(spam_key) == "reverted", (st, r))
moved = None
for _ in range(30):
    j = a.req("GET", f"/api/messages?folder={junk['id']}&limit=50")[1]["messages"]
    moved = next((m for m in j if m["subject"] == mail["subject"]), None)
    if moved:
        break
    time.sleep(2)
check("the mail is back in Junk", moved is not None)
check("revert twice is refused", a.req("POST", "/api/screening/revert", {"key": spam_key})[0] == 404)
check("unknown action refused", a.req("POST", "/api/screening/zap", {"key": spam_key})[0] == 400)

ok = sum(1 for _, v in results if v)
print(f"\n{ok}/{len(results)} passed")
sys.exit(0 if ok == len(results) else 1)
