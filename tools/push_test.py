"""iPhone push checks against the TEST instance (MAILHUB_APNS_MEMORY=1: pushes are recorded, never sent to Apple).

    bash tools/test_reset.sh && python tools/api_test.py && python tools/push_test.py

Registers made-up device tokens for alice, mails her through the test server and checks what would have gone
to Apple: a private alert (no sender or subject), the badge, the ids the phone's extension asks about, the
summary endpoint (her own mail only), the badge following reads, dead tokens dropped, sign-out ending pushes.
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
results = []


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method,
                                   headers={"X-MailHub": "1", "Content-Type": "application/json"})
        try:
            with self.op.open(r, timeout=60) as resp:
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


def sent(c):
    return c.req("GET", "/api/push/test-sent")[1]["sent"]


def wait_for(fn, timeout=60, step=1.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


TOKEN = "ab" * 32
DEAD = "dead" + "0" * 60

a, b = Client(), Client()
check("alice signs in", a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})[0] == 200)
check("bob signs in", b.req("POST", "/api/login", {"username": "bob", "password": "bob-mailhub-1"})[0] == 200)

st, r = a.req("POST", "/api/push/register", {"token": TOKEN.upper(), "environment": "production"})
check("register a device", st == 200 and r.get("enabled"), r)
check("bad token refused", a.req("POST", "/api/push/register", {"token": "xyz"})[0] == 400)
a.req("POST", "/api/push/register", {"token": DEAD, "environment": "production"})
check("register needs sign-in", Client().req("POST", "/api/push/register", {"token": TOKEN})[0] == 401)

before = len(sent(a))
aid = a.req("GET", "/api/accounts")[1][0]["id"]
subject = f"Push check {time.time():.0f}"
st, _ = a.req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": subject,
                                    "html": "<p>secret body text</p>"})
check("test mail sent", st == 200)

push = wait_for(lambda: next((p for p in sent(a)[before:] if p["payload"].get("ids")), None), 90)
check("new mail pushed", push is not None)
if push:
    aps = push["payload"]["aps"]
    text = json.dumps(push["payload"])
    check("push carries no subject or sender", subject not in text and "alice@test.local" not in text, text)
    check("alert is generic, extension may rewrite it", aps.get("mutable-content") == 1 and aps["alert"]["body"] == "New mail", aps)
    check("badge = unread inbox", isinstance(aps.get("badge"), int) and aps["badge"] >= 1, aps)
    check("sent to the live token", push["token"] == TOKEN, push["token"][:6])
    mid = push["payload"]["ids"][0]

    st, r = a.req("GET", f"/api/push/summary?ids={mid}")
    check("summary gives sender and subject", st == 200 and r["items"] and r["items"][0]["subject"] == subject, r)
    st, r = b.req("GET", f"/api/push/summary?ids={mid}")
    check("summary of someone else's mail is empty", st == 200 and r["items"] == [], r)

    time.sleep(2)
    n = len(sent(a))
    a.req("POST", "/api/actions", {"action": "read", "ids": [mid]})
    badge = wait_for(lambda: next((p for p in sent(a)[n:] if "alert" not in p["payload"]["aps"]), None), 45)
    check("reading mail sends a badge-only push", badge is not None)
    if badge:
        check("badge went down", badge["payload"]["aps"]["badge"] == aps["badge"] - 1, badge["payload"])
        check("badge push is low priority", badge["priority"] == 5)

st, r = a.req("POST", "/api/push/register", {"token": DEAD})  # re-register, then make sure a push drops it
# (it was already dropped by the first push; registering again and pushing again must drop it again)
n = len(sent(a))
a.req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": "Second check", "html": "x"})
wait_for(lambda: any(p["payload"].get("ids") for p in sent(a)[n:]), 90)
time.sleep(1)
n2 = len(sent(a))
a.req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": "Third check", "html": "x"})
wait_for(lambda: any(p["payload"].get("ids") for p in sent(a)[n2:]), 90)
dead_after = [p for p in sent(a)[n2:] if p["token"] == DEAD]
check("a token Apple calls gone is dropped", not dead_after)

# sign-out ends that phone's pushes
a2 = Client()
a2.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
other = "cd" * 32
a2.req("POST", "/api/push/register", {"token": other})
a2.req("POST", "/api/logout")
n = len(sent(a))
a.req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": "Fourth check", "html": "x"})
wait_for(lambda: any(p["payload"].get("ids") for p in sent(a)[n:]), 90)
time.sleep(1)
check("signed-out phone gets nothing", not [p for p in sent(a)[n:] if p["token"] == other])
check("signed-in phone still does", any(p["token"] == TOKEN for p in sent(a)[n:]))

# time-sensitive pushes: the household model decides (this asks the live Assistant container)
def push_for(subj, html):
    n = len(sent(a))
    a.req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": subj, "html": html})
    return wait_for(lambda: next((p for p in sent(a)[n:] if p["token"] == TOKEN and p["payload"].get("ids")), None), 120)

code = push_for("Your sign-in code", "<p>Someone is signing in to your Northwind account. Your one-time code is "
                "<b>482913</b>. It expires in 10 minutes. If this wasn't you, change your password now.</p>")
check("a sign-in code is time-sensitive", code and code["payload"]["aps"].get("interruption-level") == "time-sensitive",
      code and code["payload"]["aps"])
check("time-sensitive push still carries no subject", code and "sign-in code" not in json.dumps(code["payload"]))
sale = push_for("Our winter sale ends tonight!", "<p>Save 30% on all sweaters until midnight. Shop now and get free "
                "shipping on orders over $50.</p>")
check("a sale is not time-sensitive", sale and "interruption-level" not in sale["payload"]["aps"], sale and sale["payload"]["aps"])
chat = push_for("Photos from the weekend", "<p>Hi! Here are the photos from Saturday's hike. No rush, have a look "
                "when you get a chance.</p>")
check("ordinary personal mail is not time-sensitive", chat and "interruption-level" not in chat["payload"]["aps"],
      chat and chat["payload"]["aps"])

# mail the provider moves to Junk a minute after its push (2026-12-16: Outlook did this to two UPS notices)
SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/deskwidget_unraid"), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
       "-o", "UserKnownHostsFile=" + os.path.expanduser("~/.ssh/deskwidget_known_hosts"), "root@192.168.50.10"]
MOVE = """
import imaplib, ssl, sys
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
c = imaplib.IMAP4_SSL("172.17.0.1", 3993, ssl_context=ctx); c.login("alice@test.local", "alicepw1")
c.select("INBOX"); typ, d = c.uid("SEARCH", None, "SUBJECT", chr(34) + sys.argv[1] + chr(34))
for u in d[0].split():
    c.uid("COPY", u, "Junk"); c.uid("STORE", u, "+FLAGS", "(\\\\Deleted)")
c.expunge(); print("moved", len(d[0].split()))
"""


def provider_moves_to_junk(subj):
    p = subprocess.run(SSH + [f"docker exec -i MailHub-Test python - '{subj}'"], input=MOVE.encode(),
                       capture_output=True, timeout=120, creationflags=0x08000000)
    return (p.stdout + p.stderr).decode(errors="replace").strip()


def trial_items(show="all"):
    return a.req("GET", f"/api/spam?show={show}")[1].get("trial", {}).get("items", [])


a.req("PATCH", "/api/me", {"spam_mode": "trial"})
subj = f"Package arriving today {time.time():.0f}"
first = push_for(subj, "<p>Your package is scheduled for delivery today between 2 and 6 PM.</p>")
check("delivery notice pushed", first is not None)
if first:
    mid = first["payload"]["ids"][0]
    check("new-mail push can be replaced later", bool(first.get("collapse_id")), first)
    v = wait_for(lambda: next((v for v in trial_items() if v["message_id"] == mid and v["verdict"]), None), 90, 2)
    check("trial: MailHub says Inbox, provider Inbox", v and v["verdict"] == "inbox" and v["provider"] == "inbox", v)
    n = len(sent(a))
    out = provider_moves_to_junk(subj)
    check("provider moved it to Junk (IMAP, outside MailHub)", out.startswith("moved 1"), out)
    again = wait_for(lambda: next((p for p in sent(a)[n:] if p.get("collapse_id") == first["collapse_id"]), None), 150)
    check("its push is replaced", again is not None)
    if again:
        pl, aps = again["payload"], again["payload"]["aps"]
        check("replacement says it went to Junk", "Junk" in aps["alert"]["body"] and pl.get("junked"), pl)
        check("replacement is quiet", "sound" not in aps and aps.get("interruption-level") == "passive", aps)
        check("replacement carries no subject", subj not in json.dumps(pl), pl)
        check("a tap opens the mail in Junk", pl.get("message") == pl["junked"][0] != mid, pl)
        st, r = a.req("GET", f"/api/push/summary?ids={pl['junked'][0]}")
        check("extension can name the mail in Junk", st == 200 and r["items"] and r["items"][0]["subject"] == subj, r)
    v = wait_for(lambda: next((v for v in trial_items("disagree") if subj in (v["subject"] or "")), None), 60, 2)
    check("trial: provider's verdict is now Junk", v and v["provider"] == "junk" and v["verdict"] == "inbox", v)
    card = next((i for i in a.req("GET", "/api/screening")[1].get("items", [])
                 if i.get("kind") == "mail" and i.get("place") == "junk" and subj in json.dumps(i)), None)
    check("it shows in Screening", card is not None, [i.get("kind") for i in a.req("GET", "/api/screening")[1].get("items", [])])
a.req("PATCH", "/api/me", {"spam_mode": "auto"})

ok = sum(1 for _, v in results if v)
print(f"\n{ok}/{len(results)} passed")
sys.exit(0 if ok == len(results) else 1)
