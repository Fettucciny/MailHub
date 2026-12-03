"""End-to-end test of accounts read through Thunderbird, on the TEST setup only:
MailHub-Test (:8795) + MailHub-TestBridge + MailHub-TestTB signed in to the GreenMail test server.

    bash tools/test_reset.sh && bash tools/test_tb.sh   (then type the test password once, see HANDOFF)
    python tools/tb_test.py
"""
import json
import subprocess
import sys
import time

BASE = "http://192.168.50.10:8795"
SSH = ["ssh", "-i", __import__("os").path.expanduser("~/.ssh/deskwidget_unraid"), "-o", "BatchMode=yes",
       "-o", "IdentitiesOnly=yes", "-o",
       "UserKnownHostsFile=" + __import__("os").path.expanduser("~/.ssh/deskwidget_known_hosts"), "root@192.168.50.10"]

# reuse api_test's client without running it
src = open(__import__("os").path.join(__import__("os").path.dirname(__file__), "api_test.py"), encoding="utf-8").read()
ns = {}
exec(src.split("a = Client()")[0].replace('sys.argv[1] if len(sys.argv) > 1 else "http://192.168.50.10:8795"', repr(BASE)), ns)
Client, check, wait, results = ns["Client"], ns["check"], ns["wait"], ns["results"]


def remote(code: str) -> str:
    """Runs Python in MailHub-Test (it can reach GreenMail at 172.17.0.1)."""
    p = subprocess.run(SSH + ["docker exec -i MailHub-Test python -"], input=code.encode(), capture_output=True,
                       timeout=120, creationflags=0x08000000)
    return p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")


def greenmail_flags(subject: str, folder: str = "INBOX") -> str:
    return remote(f"""
import imapclient, ssl
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
c = imapclient.IMAPClient("172.17.0.1", port=3993, ssl=True, ssl_context=ctx)
c.login("alice@test.local", "alicepw1")
c.select_folder({folder!r}, readonly=True)
uids = c.search(["SUBJECT", {subject!r}])
print(sorted(set(f.decode() for d in c.fetch(uids, ["FLAGS"]).values() for f in d[b"FLAGS"])) if uids else "MISSING")
""").strip()


a = Client()
st, info, _ = a.req("GET", "/api/state")
if info["setup_needed"]:
    st, r, _ = a.req("POST", "/api/setup", {"username": "alice", "display": "Alice", "password": "alice-mailhub-1"})
else:
    st, r, _ = a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
check("signed in", st == 200, r)
info = a.req("GET", "/api/state")[1]
check("admin sees the Thunderbird preset", "thunderbird" in info["presets"])

st, tbl, _ = a.req("GET", "/api/thunderbird/accounts")
check("list Thunderbird accounts", st == 200 and any(t["email"] == "alice@test.local" for t in tbl), tbl)
tb = next(t for t in tbl if t["email"] == "alice@test.local")
existing = [x for x in a.req("GET", "/api/accounts")[1] if x["kind"] == "thunderbird"]
if existing:
    acct = existing[0]
else:
    st, acct, _ = a.req("POST", "/api/accounts/thunderbird", {"tb_account": tb["id"]})
    check("add Thunderbird account", st == 200, acct)
st, r, _ = a.req("POST", "/api/accounts/thunderbird", {"tb_account": tb["id"]})
check("can't add it twice", st == 409, r)


def folders():
    return [f for ac in a.req("GET", "/api/folders")[1] if ac["id"] == acct["id"] for f in ac["folders"]]


def fid(special=None, name=None):
    for f in folders():
        if (special and f["special"] == special) or (name and f["name"] == name):
            return f["id"]


def inbox_msgs(limit=200):
    i = fid("inbox")
    return a.req("GET", f"/api/messages?folder={i}&limit={limit}")[1]["messages"] if i else []


check("inbox synced", wait(lambda: len(inbox_msgs()) >= 25, 120), len(inbox_msgs()))
inbox = fid("inbox")
msgs = inbox_msgs()
digest = next(m for m in msgs if m["subject"].startswith("Weekly digest (0)"))
st, body, hdrs = a.req("GET", f"/api/messages/{digest['id']}/body", raw=True)
check("body through Thunderbird", st == 200 and b"Weekly digest" in body)
check("search Chinese body", wait(lambda: a.req("GET", "/api/search?q=" + __import__("urllib.parse").parse.quote("火锅"))[1]["messages"], 90))

# flags reach the real mailbox (GreenMail) through Thunderbird
a.req("POST", "/api/actions", {"action": "read", "ids": [digest["id"]]})
check("read reaches the server", wait(lambda: "\\Seen" in greenmail_flags("Weekly digest (0)"), 60))
a.req("POST", "/api/actions", {"action": "flag", "ids": [digest["id"]]})
check("flag reaches the server", wait(lambda: "\\Flagged" in greenmail_flags("Weekly digest (0)"), 60))
a.req("POST", "/api/actions", {"action": "unread", "ids": [digest["id"]]})
a.req("POST", "/api/actions", {"action": "unflag", "ids": [digest["id"]]})
check("unread + unflag reach the server",
      wait(lambda: not any(f in greenmail_flags("Weekly digest (0)") for f in ("Seen", "Flagged")), 60),
      greenmail_flags("Weekly digest (0)"))

# archive (creates Archive) + undo; the row keeps its id
st, r, _ = a.req("POST", "/api/actions", {"action": "archive", "ids": [digest["id"]]})
check("archive", st == 200 and r.get("undo"), r)
arch = fid(name="Archive")
check("in Archive (MailHub)", arch and a.req("GET", f"/api/messages/{digest['id']}")[1]["folder_id"] == arch)
check("in Archive (server)", wait(lambda: greenmail_flags("Weekly digest (0)", "Archive") != "MISSING", 60))
st, r2, _ = a.req("POST", "/api/undo", {"token": r["undo"]})
check("undo archive", st == 200 and a.req("GET", f"/api/messages/{digest['id']}")[1]["folder_id"] == inbox, r2)
check("back in Inbox (server)", wait(lambda: greenmail_flags("Weekly digest (0)") != "MISSING", 60))
st, body, _ = a.req("GET", f"/api/messages/{digest['id']}/body", raw=True)
check("opens after moving back", st == 200 and b"Weekly digest" in body)

# delete + undo
other = next(m for m in msgs if m["subject"].startswith("Invoice"))
st, r, _ = a.req("POST", "/api/actions", {"action": "delete", "ids": [other["id"]]})
check("delete to Trash", st == 200 and a.req("GET", f"/api/messages/{other['id']}")[1]["folder_id"] == fid("trash"), r)
st, _, _ = a.req("POST", "/api/undo", {"token": r["undo"]})
check("undo delete", a.req("GET", f"/api/messages/{other['id']}")[1]["folder_id"] == inbox)

# new mail from outside: Thunderbird picks it up (IDLE), MailHub hears its event
t0 = time.time()
SUBJ = f"Through Thunderbird {int(t0)}"
remote(f"""
import smtplib
from email.message import EmailMessage
m = EmailMessage(); m["From"] = "Dave <dave@friends.test>"; m["To"] = "alice@test.local"
m["Subject"] = "{SUBJ}"; m.set_content("hello via thunderbird")
s = smtplib.SMTP("172.17.0.1", 3025); s.send_message(m); s.quit()
""")
got = wait(lambda: any(x["subject"] == SUBJ for x in inbox_msgs(10)), 180, 2)
check(f"new mail arrives ({time.time() - t0:.0f}s)", got)

# sending through Thunderbird (to the test server only)
st, r, _ = a.req("POST", "/api/send", {"account_id": acct["id"], "to": "Bob <bob@test.local>", "subject": f"Sent by Thunderbird {int(t0)}",
                                      "html": "<p>Hello <b>Bob</b> 你好</p>",
                                      "attachments": [{"name": "note.txt", "type": "text/plain", "data": "aGVsbG8="}]})
check("send", st == 200, r)
check("in Sent", wait(lambda: fid("sent") and any(x["subject"] == f"Sent by Thunderbird {int(t0)}" for x in
                                                   a.req("GET", f"/api/messages?folder={fid('sent')}")[1]["messages"]), 120))
st, r, _ = a.req("POST", "/api/send", {"account_id": acct["id"], "to": "carol@friends.test", "subject": "Re: Weekly digest (0)",
                                      "html": "<p>Thanks!</p>", "reply_to_id": digest["id"]})
check("reply", st == 200, r)

# Thunderbird restarts: ids change; MailHub re-lists and keeps working
subprocess.run(SSH + ["docker restart MailHub-TestTB >/dev/null"], timeout=120, creationflags=0x08000000)
time.sleep(40)
st, _, _ = a.req("POST", "/api/actions", {"action": "read", "ids": [digest["id"]]})
check("action after Thunderbird restart", st == 200 and wait(lambda: "\\Seen" in greenmail_flags("Weekly digest (0)"), 90),
      greenmail_flags("Weekly digest (0)"))
a.req("POST", "/api/actions", {"action": "unread", "ids": [digest["id"]]})
n_before = len(inbox_msgs())
time.sleep(5)
check("no duplicates after restart", len(inbox_msgs()) == n_before and
      len({m["id"] for m in inbox_msgs()}) == len(inbox_msgs()))

# another household member can't see or claim Thunderbird accounts
a.req("POST", "/api/users", {"username": "kid", "display": "Kid", "password": "kid-mailhub-1"})
k = Client()
k.req("POST", "/api/login", {"username": "kid", "password": "kid-mailhub-1"})
check("non-admin: no preset", "thunderbird" not in k.req("GET", "/api/state")[1]["presets"])
check("non-admin: can't list", k.req("GET", "/api/thunderbird/accounts")[0] == 403)

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} passed" + (": failed " + ", ".join(failed) if failed else ""))
sys.exit(1 if failed else 0)
