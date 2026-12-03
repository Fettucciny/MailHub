"""TEST instance only: alice mails herself and we time how long until it is in her inbox list."""
import http.cookiejar, json, time, urllib.request
B = "http://192.168.50.10:8795"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def req(m, p, b=None):
    r = urllib.request.Request(B + p, data=json.dumps(b).encode() if b is not None else None, method=m,
                               headers={"X-MailHub": "1", "Content-Type": "application/json"})
    return json.loads(op.open(r, timeout=60).read())
req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
aid = req("GET", "/api/accounts")[0]["id"]
for n in range(3):
    subj = f"probe {time.time():.0f}"
    t0 = time.time()
    req("POST", "/api/send", {"account_id": aid, "to": "alice@test.local", "subject": subj, "html": "x"})
    t1 = time.time()
    while time.time() - t0 < 150 and not any(m["subject"] == subj for m in req("GET", "/api/messages?folder=inbox&limit=5")["messages"]):
        time.sleep(0.5)
    print(f"send {t1 - t0:.1f}s, visible after {time.time() - t0:.1f}s", flush=True)
    time.sleep(5)
