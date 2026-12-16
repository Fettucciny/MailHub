"""Screening checks against the TEST instance (made-up mail in GreenMail only).

    bash tools/test_reset.sh && python tools/api_test.py && python tools/screening_test.py

Seeds one spam decision (a mail "rescued" from Junk) and one calendar decision straight into the test database,
then lists them through /api/screening: the mail is a card to score as real mail (Inbox) or junk, and the score
moves it; the event is kept, reopened and reverted ("not relevant"). Bob must not see or touch alice's items.
Then a scam (disguised sender name, a configuration-profile lure) with the spam filter moving mail: no push, it goes
to Junk, and it shows as a card to score.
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
print(sid, cur.lastrowid, m[3], m[2])
"""
seed = seed.replace("m[3], m[2]", "m['msgid'], m['account_id']").replace(
    "c = sqlite3.connect('/data/mailhub.db')", "c = sqlite3.connect('/data/mailhub.db'); c.row_factory = sqlite3.Row")
out = ssh("docker exec -i MailHub-Test python -", seed.encode()).split()
check("seeded", len(out) == 4 and out[0].isdigit() and out[1].isdigit(), out)
spam_key, cal_key = f"mail:{out[3]}:{out[2]}", f"cal:{out[1]}"

st, r = a.req("GET", "/api/screening")
keys = {x["key"]: x for x in r.get("items", [])} if st == 200 else {}
check("list has both decisions", spam_key in keys and cal_key in keys, r)
check("both open", keys.get(spam_key, {}).get("state") == "open" and keys.get(cal_key, {}).get("state") == "open")
card = keys.get(spam_key, {})
check("mail card: where it is now, nothing about who moved it",
      card.get("kind") == "mail" and card.get("place") == "inbox" and not card.get("summary") and not card.get("reason"), card)
check("open count", r.get("open", 0) >= 2, r.get("open"))
check("bob sees none of them", not {x["key"] for x in b.req("GET", "/api/screening")[1]["items"]} & {spam_key, cal_key})
check("bob can't keep alice's item", b.req("POST", "/api/screening/keep", {"key": cal_key})[0] == 404)
check("bob can't score alice's mail", b.req("POST", "/api/screening/junk", {"key": spam_key})[0] == 404)

a.req("POST", "/api/screening/keep", {"key": cal_key})
state = lambda k: {x["key"]: x for x in a.req("GET", "/api/screening")[1]["items"]}[k]["state"]  # noqa: E731
check("keep", state(cal_key) == "kept")
a.req("POST", "/api/screening/reopen", {"key": cal_key})
check("reopen after keep", state(cal_key) == "open")

st, r = a.req("POST", "/api/screening/revert", {"key": cal_key})
check("revert calendar = not relevant", st == 200 and state(cal_key) == "reverted", (st, r))
a.req("POST", "/api/screening/reopen", {"key": cal_key})
check("reopen a reverted event puts it back", state(cal_key) == "open")

card = lambda k: {x["key"]: x for x in a.req("GET", "/api/screening")[1]["items"]}.get(k, {})  # noqa: E731


def where(subject):
    for _ in range(30):
        if any(m["subject"] == subject for m in a.req("GET", f"/api/messages?folder={junk['id']}&limit=50")[1]["messages"]):
            return "junk"
        if any(m["subject"] == subject for m in a.req("GET", "/api/messages?folder=inbox&limit=50")[1]["messages"]):
            return "inbox"
        time.sleep(2)
    return None


st, r = a.req("POST", "/api/screening/junk", {"key": spam_key})
check("score as junk", st == 200 and card(spam_key).get("choice") == "junk" and card(spam_key).get("state") == "done", (st, r))
check("the mail went to Junk", where(mail["subject"]) == "junk" and card(spam_key).get("place") == "junk", card(spam_key))
st, r = a.req("POST", "/api/screening/real", {"key": spam_key})
check("change it to real mail", st == 200 and card(spam_key).get("choice") == "real", (st, r))
time.sleep(4)
check("the mail is back in the Inbox", where(mail["subject"]) == "inbox" and card(spam_key).get("place") == "inbox", card(spam_key))
check("older apps' swipe right means real", a.req("POST", "/api/screening/keep", {"key": spam_key})[0] == 200
      and card(spam_key).get("choice") == "real")
check("a calendar event can't be scored", a.req("POST", "/api/screening/junk", {"key": cal_key})[0] == 400)
check("unknown action refused", a.req("POST", "/api/screening/zap", {"key": spam_key})[0] == 400)

# a scam, with the filter moving mail: never pushed, moved to Junk, a purple card to score
TOKEN = "ef" * 32
a.req("POST", "/api/push/register", {"token": TOKEN, "environment": "production"})
a.req("PATCH", "/api/me", {"spam_mode": "auto"})
sent_before = len(a.req("GET", "/api/push/test-sent")[1]["sent"])
scam_subject = f"Your Request to Change Phone Number Is Being Reviewed {time.time():.0f}"
send = f"""
import smtplib, time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
m = EmailMessage()
m["From"] = "\\U000e0139N\\u043erthw\\u0456nd B\\u0585nk <alerts@olstudio-fake.test>"
m["To"] = "alice@test.local"; m["Subject"] = {scam_subject!r}
m["Date"] = formatdate(time.time(), localtime=True); m["Message-ID"] = make_msgid(domain="olstudio-fake.test")
m.set_content("A .mobileconfig file for use with iOS for iPhone/iPad is attached to this message. Install the "
              "profile to keep your account. Do not reply to this automated message.")
s = smtplib.SMTP("172.17.0.1", 3025); s.send_message(m); s.quit(); print("sent")
"""
check("scam sent", "sent" in ssh("docker exec -i MailHub-Test python -", send.encode()))
check("scam moved to Junk", where(scam_subject) == "junk")
scam = None
for _ in range(20):
    scam = next((x for x in a.req("GET", "/api/screening")[1]["items"] if x["title"] == scam_subject), None)
    if scam:
        break
    time.sleep(2)
check("scam is a card to score, in Junk (purple)", scam and scam["kind"] == "mail" and scam["place"] == "junk"
      and scam["state"] == "open", scam)
time.sleep(5)
pushed = [p for p in a.req("GET", "/api/push/test-sent")[1]["sent"][sent_before:]
          if scam and scam["message_id"] in (p["payload"].get("ids") or [])]
check("scam was never pushed", scam is not None and not pushed, pushed)
st, msg = a.req("GET", f"/api/messages/{scam['message_id']}") if scam else (0, {})
check("reader warns about it", st == 200 and any("disguised" in w for w in msg.get("risk_reasons", [])),
      msg.get("risk_reasons") if isinstance(msg, dict) else msg)
if scam:
    a.req("POST", "/api/screening/junk", {"key": scam["key"]})
    check("scoring the scam as junk keeps it there", card(scam["key"]).get("choice") == "junk" and where(scam_subject) == "junk")
a.req("PATCH", "/api/me", {"spam_mode": "auto"})
a.req("POST", "/api/push/unregister", {"token": TOKEN})

ok = sum(1 for _, v in results if v)
print(f"\n{ok}/{len(results)} passed")
sys.exit(0 if ok == len(results) else 1)
