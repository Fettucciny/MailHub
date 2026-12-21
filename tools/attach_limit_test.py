"""Attachment size limits, on the TEST instance (:8795 + GreenMail, after tools/test_reset.sh and tools/api_test.py).
Labels alice's test account iCloud for a moment to get a provider's limit."""
import base64
import os
import subprocess
import time

src = open(os.path.join(os.path.dirname(__file__), "api_test.py"), encoding="utf-8").read()
exec(src.split("a = Client()")[0])  # Client, check, wait
SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/deskwidget_unraid"), "-o", "BatchMode=yes", "root@192.168.50.10"]


def preset(name):
    code = (f"import glob,sqlite3\nc=sqlite3.connect(glob.glob('/data/*.db')[0],timeout=20)\n"
            f"c.execute(\"UPDATE accounts SET preset='{name}' WHERE email='alice@test.local'\")\nc.commit()\n")
    subprocess.run(SSH + ["docker exec -i MailHub-Test python -"], input=code.encode(), check=True, creationflags=0x08000000)


a = Client()
check("login", a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})[0] == 200)
acct = lambda: next(x for x in a.req("GET", "/api/folders")[1] if x["email"] == "alice@test.local")  # noqa: E731
me = acct()


def send(subject, mb, **more):
    data = base64.b64encode(bytes(int(mb * 1e6))).decode()
    return a.req("POST", "/api/send", {"account_id": me["id"], "to": "bob@test.local", "subject": subject, "html": "<p>x</p>",
                                       "attachments": [{"name": "big.bin", "type": "", "data": data}], **more})[:2]


check("own server: MailHub's 40 MB", (me["attach_limit"], me["attach_limit_of"]) == (40_000_000, ""), me)
st, r = send("41 MB", 41)
check("41 MB refused", st == 413 and "MailHub" in r["error"], (st, r))
preset("icloud")
try:
    x = acct()
    check("iCloud: 20 MB", (x["attach_limit"], x["attach_limit_of"]) == (20_000_000, "iCloud"), x)
    st, r = send("21 MB", 21)
    check("21 MB refused", st == 413 and "Too big for iCloud: 21.0 MB" in r["error"], (st, r))
    st, r = send("21 MB later", 21, send_at=time.time() + 86400)
    check("21 MB not scheduled", st == 413, (st, r))
    check("nothing in Scheduled", not a.req("GET", "/api/scheduled")[1]["scheduled"])
    st, r = send("19 MB fits", 19, to="alice@test.local")  # to alice: its arrival makes the worker look at Sent now, not at the next round
    check("19 MB sent", st == 200, (st, r))
finally:
    preset("custom")
sent = next(f["id"] for f in acct()["folders"] if f["special"] == "sent")
m = wait(lambda: next((x for x in a.req("GET", f"/api/messages?folder={sent}")[1]["messages"] if x["subject"] == "19 MB fits"), None), 45)
check("19 MB in Sent", m)
if m:
    att = a.req("GET", f"/api/messages/{m['id']}")[1]["attachments"]
    check("with its attachment", [(x["name"], x["size"]) for x in att] == [("big.bin", 19_000_000)], att)
    st, r = a.req("POST", "/api/send", {"account_id": me["id"], "to": "bob@test.local", "subject": "Fwd", "html": "x", "forward_of": m["id"],
                                       "attachments": [{"name": "b", "data": base64.b64encode(bytes(22_000_000)).decode()}]})[:2]
    check("forwarded attachments count", st == 413 and "41.0 MB" in r["error"], (st, r))
print(sum(ok for _, ok in results), "of", len(results), "passed")
