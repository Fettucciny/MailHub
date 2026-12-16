"""Stands in for DeskWidget's relay on the TEST instance, for screenshots (tools/drive.sh avail / eventavail):
answers directory searches and free/busy as alice's PC, with made-up people only. fake_pc.py [seconds]"""
import json
import sys
import time
import urllib.request
import http.cookiejar

BASE = "http://192.168.50.10:8795"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def req(method, path, body=None):
    r = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={"X-MailHub": "1", "Content-Type": "application/json"})
    with op.open(r, timeout=40) as resp:
        return json.loads(resp.read() or b"null")


PEOPLE = [{"name": "Jane Smithson", "email": "jsmith@uni.test", "info": "Lecturer · Physics"},
          {"name": "Jamal Smith", "email": "jamal@uni.test", "info": "Graduate student · Chemistry"},
          {"name": "Janet Smits", "email": "jsmits@uni.test", "info": "Advisor · Engineering"}]
req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
end = time.time() + float(sys.argv[1] if len(sys.argv) > 1 else 60)
while time.time() < end:
    for j in req("GET", "/api/relay/next?wait=5")["jobs"]:
        if j["kind"] == "directory":
            res = PEOPLE
        else:
            day0 = time.mktime(time.localtime(j["args"]["start"])[:3] + (0, 0, 0, 0, 0, -1))
            res = {"start": day0, "minutes": 30, "people": {}}
            for k, e in enumerate(j["args"]["emails"]):
                pattern = ""
                for d in range(j["args"]["days"]):
                    day = ["0"] * 48
                    for s0, n, v in ((18 + (k + d) % 4, 2, "2"), (26 + (k * 3 + d) % 6, 3, "2"), (30 + d % 3, 1, "1")):
                        day[s0:s0 + n] = [v] * n
                    if (k + d) % 5 == 4:
                        day[16:36] = ["3"] * 20
                    pattern += "".join(day)
                res["people"][e] = {"slots": pattern} if e.endswith("uni.test") or e.startswith("alice") else {"error": "Outlook can't see their calendar"}
        req("POST", "/api/relay/answer", {"id": j["id"], "result": res})
