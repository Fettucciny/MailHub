"""End-to-end test of a MailHub TEST instance (port 8795, GreenMail accounts only). Never point it at real mail.

    python tools/api_test.py [base_url]
"""
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.50.10:8795"
results = []


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method, path, body=None, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method, headers={"X-MailHub": "1", "Content-Type": "application/json"})
        try:
            with self.op.open(r, timeout=120) as resp:
                b = resp.read()
                return resp.status, (b if raw else json.loads(b or b"null")), dict(resp.headers)
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b), dict(e.headers)
            except Exception:
                return e.code, b, dict(e.headers)


def check(name, ok, info=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""))


def wait(fn, timeout=60, every=2):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    return None


a = Client()
st, info, _ = a.req("GET", "/api/state")
check("state", st == 200 and "presets" in info)
if info["setup_needed"]:
    st, r, _ = a.req("POST", "/api/setup", {"username": "alice", "display": "Alice", "password": "alice-mailhub-1"})
    check("setup admin", st == 200, r)
else:
    st, r, _ = a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
    check("login", st == 200, r)

# CSRF guard
r0 = urllib.request.Request(BASE + "/api/logout", data=b"{}", method="POST")
try:
    urllib.request.urlopen(r0)
    check("csrf header required", False)
except urllib.error.HTTPError as e:
    check("csrf header required", e.code == 403)

st, r, _ = a.req("POST", "/api/accounts", {"preset": "custom", "email": "alice@test.local", "name": "Alice", "secret": "wrong",
                                         "imap_host": "172.17.0.1", "imap_port": 3993, "smtp_host": "172.17.0.1",
                                         "smtp_port": 3465, "smtp_tls": "ssl"})
check("bad password refused", st == 400, r)
st, acct, _ = a.req("POST", "/api/accounts", {"preset": "custom", "email": "alice@test.local", "name": "Alice", "secret": "alicepw1",
                                            "imap_host": "172.17.0.1", "imap_port": 3993, "smtp_host": "172.17.0.1",
                                            "smtp_port": 3465, "smtp_tls": "ssl"})
check("add account", st == 200, acct)


def folders():
    return a.req("GET", "/api/folders")[1]


def fid(special=None, name=None):
    for ac in folders():
        for f in ac["folders"]:
            if (special and f["special"] == special) or (name and f["name"] == name):
                return f["id"]


ok = wait(lambda: (fid("inbox") and a.req("GET", f"/api/messages?folder={fid('inbox')}")[1]["messages"]), 60)
check("inbox synced", ok)
inbox = fid("inbox")
lst = a.req("GET", f"/api/messages?folder={inbox}&limit=10")[1]
check("list paging", len(lst["messages"]) == 10 and lst["more"])
last = lst["messages"][-1]
page2 = a.req("GET", f"/api/messages?folder={inbox}&limit=10&before_date={last['date']}&before_id={last['id']}")[1]
check("list page 2", page2["messages"] and page2["messages"][0]["id"] not in {m["id"] for m in lst["messages"]})
allin = a.req("GET", "/api/messages?folder=inbox&limit=200")[1]["messages"]
check("unified inbox", len(allin) >= 30)

digest = next(m for m in allin if m["subject"].startswith("Weekly digest (0)"))
st, m, _ = a.req("GET", f"/api/messages/{digest['id']}")
check("open message", st == 200 and m["subject"].startswith("Weekly digest"))
st, body, hdrs = a.req("GET", f"/api/messages/{digest['id']}/body", raw=True)
body = body.decode()
check("body served with CSP", "script-src 'none'" in hdrs.get("Content-Security-Policy", ""))
check("script removed", "<script" not in body.lower())
check("tracking pixel removed", "track.gif" not in body)
check("html kept", "Weekly digest" in body and "color:#1f6feb" in body)

chinese = wait(lambda: a.req("GET", "/api/search?q=" + urllib.request.quote("火锅"))[1]["messages"], 60)
check("search chinese body", chinese)
check("search subject", a.req("GET", "/api/search?q=Invoice")[1]["messages"])

# flags
st, _, _ = a.req("POST", "/api/actions", {"action": "read", "ids": [digest["id"]]})
check("mark read", st == 200 and a.req("GET", f"/api/messages/{digest['id']}")[1]["seen"])
a.req("POST", "/api/actions", {"action": "flag", "ids": [digest["id"]]})
check("flag", any(x["id"] == digest["id"] for x in a.req("GET", "/api/messages?folder=flagged")[1]["messages"]))
a.req("POST", "/api/actions", {"action": "unread", "ids": [digest["id"]]})
a.req("POST", "/api/actions", {"action": "unflag", "ids": [digest["id"]]})

# archive + undo
st, r, _ = a.req("POST", "/api/actions", {"action": "archive", "ids": [digest["id"]]})
check("archive", st == 200 and r.get("undo"), r)
arch = fid(name="Archive")
check("archived into Archive", arch and a.req("GET", f"/api/messages/{digest['id']}")[1]["folder_id"] == arch)
st, r, _ = a.req("POST", "/api/undo", {"token": r["undo"]})
check("undo archive", st == 200 and a.req("GET", f"/api/messages/{digest['id']}")[1]["folder_id"] == inbox)

# reply quote and send
st, q, _ = a.req("GET", f"/api/messages/{digest['id']}/quote")
check("quote", st == 200 and q["reply_to"][0]["email"] == "carol@friends.test")
st, r, _ = a.req("POST", "/api/send", {"account_id": acct["id"], "to": "Bob <bob@test.local>", "subject": "Test from MailHub",
                                      "html": "<p>Hello <b>Bob</b> 你好</p>", "reply_to_id": None,
                                      "attachments": [{"name": "note.txt", "type": "text/plain", "data": "aGVsbG8="}]})
check("send", st == 200, r)
sent = fid("sent")
check("saved to Sent", wait(lambda: any(x["subject"] == "Test from MailHub" for x in
                                        a.req("GET", f"/api/messages?folder={sent}")[1]["messages"]), 40))

# push: a mail to yourself should appear within seconds (IMAP IDLE), not on the 2-minute poll
t0 = time.time()
a.req("POST", "/api/send", {"account_id": acct["id"], "to": "alice@test.local", "subject": "Push test", "html": "<p>ping</p>"})
got = wait(lambda: any(x["subject"] == "Push test" for x in a.req("GET", f"/api/messages?folder={inbox}&limit=5")[1]["messages"]), 150, 1)
check(f"new mail pushed ({time.time() - t0:.0f}s)", got and time.time() - t0 < 10)

# spam filter: Bob's dinner mail was put in Junk by "the provider"; alice has written to Bob -> rescued
resc = wait(lambda: [l for l in a.req("GET", "/api/spam")[1]["log"] if l["action"] == "rescue"], 90, 3)
check("spam filter rescued known sender", resc and "Dinner" in resc[0]["subject"], resc)
junk = fid("junk")
jl = a.req("GET", f"/api/messages?folder={junk}")[1]["messages"]
check("real spam stays in junk", any("won" in x["subject"] for x in jl) and not any("Dinner" in x["subject"] for x in jl))
sp = a.req("GET", "/api/spam")[1]
check("spam model service reachable", sp["status"]["service"] is True, sp["status"])
if resc:
    st, r, _ = a.req("POST", "/api/spam/undo", {"log_id": resc[0]["id"]})
    check("undo rescue", st == 200 and any("Dinner" in x["subject"] for x in a.req("GET", f"/api/messages?folder={junk}")[1]["messages"]), r)

# mark as spam / not spam (labels)
victim = next(m for m in allin if m["from"] == "orders@shop.test")
st, r, _ = a.req("POST", "/api/actions", {"action": "spam", "ids": [victim["id"]]})
check("mark spam moves to junk", st == 200 and a.req("GET", f"/api/messages/{victim['id']}")[1]["folder_id"] == junk, r)
a.req("POST", "/api/undo", {"token": r["undo"]})

# delete (GreenMail has no Trash: permanent) on one message
gone = allin[-1]["id"]
st, r, _ = a.req("POST", "/api/actions", {"action": "delete", "ids": [gone]})
check("delete", st == 200 and a.req("GET", f"/api/messages/{gone}")[0] == 404, r)

# household: second user can't see alice's mail
st, r, _ = a.req("POST", "/api/users", {"username": "bob", "display": "Bob", "password": "bob-mailhub-1"})
check("add household user", st == 200, r)
b = Client()
st, r, _ = b.req("POST", "/api/login", {"username": "bob", "password": "bob-mailhub-1"})
check("second user login", st == 200)
check("isolation: other user's message", b.req("GET", f"/api/messages/{digest['id']}")[0] == 404)
check("isolation: folders empty", b.req("GET", "/api/folders")[1] == [])
check("non-admin can't list users", b.req("GET", "/api/users")[0] == 403)
st, r, _ = b.req("POST", "/api/login", {"username": "bob", "password": "nope"})
check("wrong password", st == 401)

print(f"\n{sum(ok for _, ok in results)}/{len(results)} passed")
