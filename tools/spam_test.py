"""Spam filter checks on the TEST instance (MailHub-Test :8795 + GreenMail), never real mail.

Run after a fresh `bash tools/test_reset.sh` and `python tools/api_test.py` (which sets up alice and her account):

    python tools/spam_test.py [base_url]

1. The loop guard: a mail MailHub rescued from Junk that "the provider" puts back stays in Junk (2026-12-15:
   Outlook re-junked a parking receipt and MailHub rescued it 13 times).
2. Undo of that rescue still works although the mail's row changed.
3. The trial: verdicts on the last two weeks and on new mail, no moves, feedback.
Reports progress to DeskWidget's Computation window (the Junk poll makes this take a few minutes).
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "DeskWidget", "progress"))
from deskwidget_progress import Progress  # noqa: E402

import http.cookiejar  # noqa: E402
import json  # noqa: E402
import types  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.50.10:8795"


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method,
                                   headers={"X-MailHub": "1", "Content-Type": "application/json"})
        try:
            with self.op.open(r, timeout=120) as resp:
                return resp.status, json.loads(resp.read() or b"null"), dict(resp.headers)
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b), dict(e.headers)
            except Exception:  # noqa: BLE001
                return e.code, b, dict(e.headers)


def check(name, ok, info=""):
    t.results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""), flush=True)


def wait(fn, timeout=60, every=2):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    return None


t = types.SimpleNamespace(Client=Client, check=check, wait=wait, results=[])

SSH = ["ssh", "-i", os.path.expanduser("~/.ssh/deskwidget_unraid"), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
       "-o", "UserKnownHostsFile=" + os.path.expanduser("~/.ssh/deskwidget_known_hosts"), "root@192.168.50.10"]

GREENMAIL = '''
import imapclient, smtplib, ssl, time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
def mail(frm, subject, body, auth=True, when=None):
    m = EmailMessage(); m["From"], m["To"], m["Subject"] = frm, "alice@test.local", subject
    m["Date"] = formatdate(when or time.time(), localtime=True); m["Message-ID"] = make_msgid(domain="spamtest.test")
    if auth: m["Authentication-Results"] = "mx.test; dkim=pass header.d=x; spf=pass smtp.mailfrom=x; dmarc=pass"
    m.set_content(body); return m
c = imapclient.IMAPClient("172.17.0.1", port=3993, ssl=True, ssl_context=ctx); c.login("alice@test.local", "alicepw1")
'''


def remote(code: str) -> str:
    """Runs Python in the test container (it reaches GreenMail on 172.17.0.1)."""
    p = subprocess.run(SSH + ["docker exec -i MailHub-Test python -"], input=GREENMAIL + code, text=True,
                       capture_output=True, timeout=120)
    if p.returncode:
        raise RuntimeError(p.stderr[-2000:])
    return p.stdout.strip()


a = t.Client()
st, r, _ = a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
t.check("login", st == 200, r)
folders = a.req("GET", "/api/folders")[1]
acct = folders[0]
fid = {f["special"]: f["id"] for f in acct["folders"] if f.get("special")}
inbox, junk = fid["inbox"], fid["junk"]


def find(folder, subject):
    return [m for m in a.req("GET", f"/api/messages?folder={folder}&limit=100")[1]["messages"] if subject in (m["subject"] or "")]


def log_for(subject):
    return [l for l in a.req("GET", "/api/spam")[1]["log"] if subject in (l["subject"] or "")]


with Progress("MailHub spam tests", total=8, unit="steps") as job:
    # 1. a sender alice reads (two read, authenticated mails), then a receipt from them lands in Junk
    a.req("PATCH", "/api/me", {"spam_mode": "auto"})
    remote('''
for i in range(2):
    c.append("INBOX", mail("Parking <receipts@parking.test>", f"Parking Receipt {i}", "Your receipt.", when=time.time() - 3600 * (5 + i)).as_bytes(), flags=[imapclient.SEEN])
time.sleep(8)
c.append("Junk", mail("Parking <receipts@parking.test>", "Parking Receipt - MeterPay", "Your parking receipt: $2.50.").as_bytes())
''')
    job.update(1, message="waiting for the Junk poll (up to 3 min)")
    resc = t.wait(lambda: log_for("MeterPay"), 240, 5)
    t.check("rescued by sender history", resc and resc[0]["action"] == "rescue" and find(inbox, "MeterPay"), resc)
    t.check("rescue logged with its Message-ID", resc and resc[0].get("msgid"), resc)

    # 2. "the provider" puts it back in Junk (as Outlook did)
    job.update(2, message="moving it back to Junk like Outlook did")
    remote('''
c.select_folder("INBOX")
uids = [u for u, d in c.fetch(c.search(["SUBJECT", "MeterPay"]), ["ENVELOPE"]).items()]
c.move(uids, "Junk")
print(len(uids))
''')
    job.update(3, message="waiting for MailHub to see it in Junk again")
    back = t.wait(lambda: [m for m in find(junk, "MeterPay") if (m.get("spam_note") or "").startswith("returned")], 240, 5)
    t.check("back in Junk: noted, not rescued again", back, find(junk, "MeterPay"))
    time.sleep(10)
    t.check("still exactly one rescue", len(log_for("MeterPay")) == 1, log_for("MeterPay"))
    t.check("still in Junk", find(junk, "MeterPay") and not find(inbox, "MeterPay"))

    # 3. Undo of that rescue finds the mail by Message-ID (its row id changed) and doesn't move it
    job.update(4, message="undo")
    st, r, _ = a.req("POST", "/api/spam/undo", {"log_id": resc[0]["id"]} if resc else {"log_id": 0})
    t.check("undo after the provider moved it", st == 200 and find(junk, "MeterPay"), (st, r))

    # 4. the trial: switching it on judges the last two weeks; nothing moves
    job.update(5, message="trial: judging the last two weeks")
    before_log = len(a.req("GET", "/api/spam")[1]["log"])
    before = {f: len(a.req("GET", f"/api/messages?folder={f}&limit=200")[1]["messages"]) for f in (inbox, junk)}
    st, r, _ = a.req("PATCH", "/api/me", {"spam_mode": "trial"})
    t.check("trial mode accepted", st == 200 and a.req("GET", "/api/spam")[1]["mode"] == "trial", r)

    def settled():
        tr = a.req("GET", "/api/spam?show=all")[1]["trial"]
        return tr if tr["items"] and not tr["counts"].get("pending") and not tr["backfilling"] else None
    tr = t.wait(settled, 420, 10)
    t.check("trial: verdicts for recent mail", tr and len(tr["items"]) >= 30, tr and tr["counts"])
    if tr:
        won = [v for v in tr["items"] if "won" in (v["subject"] or "")]
        t.check("trial: lottery spam -> Junk", won and won[0]["verdict"] == "junk", won)
        mm = [v for v in tr["items"] if "MeterPay" in (v["subject"] or "")]
        t.check("trial: one verdict per mail (Message-ID)", len(mm) == 1, mm)
        print("  counts:", tr["counts"])

    # 5. new mail during the trial gets a verdict too
    job.update(6, message="trial: new mail")
    remote('''
s = smtplib.SMTP("172.17.0.1", 3025)
s.send_message(mail("Rolex Deals <deals@cheap-watches.test>", "Replica watches 90% off!!!", "Best replica Rolex, buy now, limited offer, send payment by gift card.", auth=False))
s.quit()
''')
    nv = t.wait(lambda: [v for v in a.req("GET", "/api/spam?show=all")[1]["trial"]["items"]
                         if "Replica" in (v["subject"] or "") and v["verdict"]], 240, 5)
    t.check("trial: new mail judged", nv and nv[0]["provider"] == "inbox", nv)
    t.check("trial: spam in the Inbox -> MailHub says Junk", nv and nv[0]["verdict"] == "junk", nv)

    job.update(7, message="trial: nothing moved, feedback")
    after = {f: len(a.req("GET", f"/api/messages?folder={f}&limit=200")[1]["messages"]) for f in (inbox, junk)}
    t.check("trial: nothing moved", after[junk] == before[junk] and after[inbox] == before[inbox] + 1, (before, after))
    t.check("trial: nothing logged", len(a.req("GET", "/api/spam")[1]["log"]) == before_log)
    if nv:
        v = nv[0]
        st, r, _ = a.req("POST", "/api/spam/trial/feedback", {"account_id": v["account_id"], "msgid": v["msgid"], "who": "mailhub"})
        fb = a.req("GET", "/api/spam")[1]["trial"]["feedback"]
        t.check("trial: feedback saved", st == 200 and fb.get("mailhub") == 1, (st, r, fb))
        st, r, _ = a.req("POST", "/api/spam/trial/feedback", {"account_id": v["account_id"], "msgid": v["msgid"], "who": "me"})
        t.check("trial: bad feedback refused", st == 400, (st, r))
    st, r, _ = a.req("POST", "/api/spam/trial/feedback", {"account_id": acct["id"], "msgid": "<nope@x>", "who": "mailhub"})
    t.check("trial: unknown mail -> 404", st == 404, (st, r))
    dinner = log_for("Dinner")
    t.check("an undone rescue isn't repeated (api_test undid Bob's dinner mail)", len(dinner) == 1 and dinner[0]["undone"], dinner)
    job.update(8)

failed = [n for n, ok in t.results if not ok]
print(f"\n{len(t.results) - len(failed)}/{len(t.results)} passed" + (f"; failed: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
