"""Checks of the 2026-12-23 features on the TEST instance (MailHub-Test :8795, GreenMail, the throwaway Radicale), never
real mail: undo send, drafts, conversations, invitations, unsubscribe, search filters, changed events and trips.

    bash tools/test_reset.sh && python tools/api_test.py && python tools/more_test.py
Uses the Assistant model for the mails without an invite (as cal_test.py does).
"""
import base64
import datetime as dt
import os
import sys
import time

L = {"__file__": __file__}
exec(open(os.path.join(os.path.dirname(__file__), "spam_test.py"), encoding="utf-8").read().split("a = t.Client()")[0], L)
t, remote, Progress = L["t"], L["remote"], L["Progress"]
import subprocess


_remote = remote


def remote(code: str) -> str:
    out = _remote(code)
    if "Traceback" in out:
        print(out[-1500:])
    return out


def ssh(cmd: str) -> str:
    p = subprocess.run(L["SSH"] + [cmd], capture_output=True, text=True, timeout=300)
    return (p.stdout + p.stderr).strip()


a = t.Client()
st, r, _ = a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
t.check("login", st == 200, r)
ACCT = a.req("GET", "/api/folders")[1][0]["id"]
day = dt.date.today() + dt.timedelta(days=9)


def find(subject, view="inbox"):
    return next((m for m in a.req("GET", f"/api/messages?folder={view}&limit=200")[1]["messages"] if m["subject"] == subject), None)


def cal(title=None):
    ev = a.req("GET", "/api/calendar")[1]["events"]
    return [e for e in ev if e["status"] == "added" and (title is None or title.lower() in e["title"].lower())]


def bobs(subject, box="INBOX"):
    return remote(f'''
import imapclient, ssl
x = ssl.create_default_context(); x.check_hostname = False; x.verify_mode = ssl.CERT_NONE
b = imapclient.IMAPClient("172.17.0.1", 3993, ssl=True, ssl_context=x); b.login("bob@test.local", "bobpw123")
b.select_folder({box!r}); ids = b.search(["SUBJECT", {subject!r}])
print(len(ids))
for d in b.fetch(ids, ["BODY.PEEK[]"]).values(): print(d[b"BODY[]"].decode(errors="replace"))
''')


with Progress("MailHub new feature tests", total=7, unit="parts") as job:
    # ---------------------------------------------------------------- drafts
    job.update(0, message="drafts")
    st, d, _ = a.req("POST", "/api/drafts", {"account_id": ACCT, "to": "bob@test.local", "subject": "Draft one",
                                             "html": "<div>Half a <b>sentence</b></div><br><div class=\"mh-signature\">-- <br>Alice</div>"})
    t.check("a draft is saved", st == 200 and d["rev"] == 1, d)
    st, d2, _ = a.req("POST", "/api/drafts", {"id": d["id"], "rev": 1, "account_id": ACCT, "to": "bob@test.local", "subject": "Draft one, more", "html": "<div>x</div>"})
    t.check("and saved over", st == 200 and d2 == {"id": d["id"], "rev": 2}, d2)
    st, r, _ = a.req("POST", "/api/drafts", {"id": d["id"], "rev": 1, "account_id": ACCT, "subject": "stale", "html": ""})
    t.check("an old copy can't overwrite a newer one", st == 409, r)
    st, f, _ = a.req("POST", f"/api/drafts/{d['id']}/files", {"name": "notes.txt", "type": "text/plain", "data": base64.b64encode(b"hello").decode()})
    full = a.req("GET", f"/api/drafts/{d['id']}")[1]
    t.check("a file goes with it", st == 200 and full["files"][0]["name"] == "notes.txt" and full["files"][0]["size"] == 5, full)
    listed = a.req("GET", "/api/drafts")[1]["drafts"]
    t.check("it is listed", listed and listed[0]["subject"] == "Draft one, more" and listed[0]["files"] == 1, listed)
    other = t.Client()
    t.check("nobody else can read it", other.req("GET", f"/api/drafts/{d['id']}")[0] == 401)
    t.check("and it can be deleted", a.req("DELETE", f"/api/drafts/{d['id']}")[0] == 200 and not a.req("GET", "/api/drafts")[1]["drafts"])

    # ---------------------------------------------------------------- undo send
    job.update(1, message="undo send")
    def send(subject, wait, **more):
        body = {"account_id": ACCT, "to": "bob@test.local", "subject": subject, "html": "<div>Hi Bob</div>", "undo_s": wait,
                "attachments": [{"name": "a.txt", "type": "text/plain", "data": base64.b64encode(b"abc").decode()}]}
        body["draft"] = {"to": body["to"], "subject": subject, "html": "<div>Hi Bob</div>", "mode": "new", **more}
        return a.req("POST", "/api/send", body)
    st, r, _ = send("Undo me", 8)
    t.check("sending waits", st == 200 and r.get("undo"), r)
    t.check("it isn't in Drafts or Scheduled meanwhile", not a.req("GET", "/api/drafts")[1]["drafts"]
            and not a.req("GET", "/api/scheduled")[1]["scheduled"])
    st, u, _ = a.req("POST", f"/api/send/{r['undo']}/undo", {})
    back = a.req("GET", f"/api/drafts/{u.get('draft')}")[1] if st == 200 else {}
    t.check("undo gives the mail back, files too", back.get("subject") == "Undo me" and back["files"][0]["name"] == "a.txt", back)
    st, r2, _ = send("Send me", 3)
    time.sleep(7)
    t.check("without undo it goes out", bobs("Send me").startswith("1"), "")
    t.check("the undone one never does", bobs("Undo me").startswith("0"), "")
    t.check("too late to undo then", a.req("POST", f"/api/send/{r2['undo']}/undo", {})[0] == 409)
    t.check("and no draft is left of it", [x["subject"] for x in a.req("GET", "/api/drafts")[1]["drafts"]] == ["Undo me"])

    # ---------------------------------------------------------------- mails for the rest
    job.update(2, message="invitations")
    print(ssh("docker rm -f MailHub-TestCal >/dev/null 2>&1; docker run -d --name MailHub-TestCal --net=bridge "
              "-l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-testcal.png "
              "-p 172.17.0.1:5232:5232 -e RADICALE_CONFIG=/etc/radicale/config tomsquest/docker-radicale:latest >/dev/null "
              "&& sleep 6 && docker exec MailHub-TestCal sh -c 'printf \"[auth]\\ntype = none\\n[server]\\nhosts = 0.0.0.0:5232\\n"
              "[storage]\\nfilesystem_folder = /data/collections\\n\" > /config/config' && docker restart MailHub-TestCal "
              ">/dev/null && sleep 5 && echo caldav up"))
    st, r, _ = a.req("POST", "/api/calendar", {"server": "http://172.17.0.1:5232", "username": "alice", "password": "x", "create_name": "MailHub"})
    t.check("calendar connected", st == 200, r)
    remote(f'''
import smtplib, time
from email.message import EmailMessage
from email.utils import formatdate
s = smtplib.SMTP("172.17.0.1", 3025)
def send(subject, text, mid, ref=None, ics=None, frm="Carla Tester <carla@test.local>", head=(), when=0):
    m = EmailMessage(); m["From"] = frm; m["To"] = "alice@test.local"; m["Subject"] = subject
    m["Date"] = formatdate(time.time() + when, localtime=True); m["Message-ID"] = mid
    if ref: m["In-Reply-To"] = ref.split()[-1]; m["References"] = ref
    for k, v in head: m[k] = v
    m.set_content(text)
    if ics: m.add_attachment(ics.encode(), maintype="text", subtype="calendar", filename="invite.ics", params={{"method": "REQUEST"}})
    s.send_message(m)
ics = """BEGIN:VCALENDAR
METHOD:REQUEST
PRODID:test
VERSION:2.0
BEGIN:VEVENT
UID:%s@inv.test
SEQUENCE:0
DTSTART:{day:%Y%m%d}T%s0000Z
DTEND:{day:%Y%m%d}T%s0000Z
SUMMARY:%s
LOCATION:Room 5
ORGANIZER;CN=Bob Tester:mailto:bob@test.local
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:alice@test.local
END:VEVENT
END:VCALENDAR
""".replace("\\n", "\\r\\n")
send("Budget review", "Please join.", "<inv1@inv.test>", ics=ics % ("one", 16, 17, "Budget review"))
send("Lab tour", "Please join.", "<inv2@inv.test>", ics=ics % ("two", 16, 18, "Lab tour"), when=1)
send("Paint colours", "Which blue?", "<p1@conv.test>", when=-3000)
send("Re: Paint colours", "The second reply.", "<p3@conv.test>", ref="<p1@conv.test> <p2@conv.test>", when=-1000)
send("Re: Paint colours", "The first reply.", "<p2@conv.test>", ref="<p1@conv.test>", when=-2000)
send("Weekly deals", "Buy things.", "<n1@news.test>", frm="Shop News <news@deals.test>",
     head=[("List-Unsubscribe", "<mailto:bob@test.local?subject=leave%20list%2042>")])
send("Odd list", "Hello.", "<n2@news.test>", frm="Odd <odd@deals.test>",
     head=[("List-Unsubscribe", "<https://localhost:1/x>"), ("List-Unsubscribe-Post", "List-Unsubscribe=One-Click")])
''')
    inv = t.wait(lambda: find("Lab tour"), 150, 4)
    t.wait(lambda: len(cal("Budget review") + cal("Lab tour")) == 2, 90, 4)
    v = a.req("GET", f"/api/messages/{inv['id']}/invite")[1]["invite"]
    t.check("the invitation is read", v and v["organizer"] == "bob@test.local" and v["answer"] is None and v["location"] == "Room 5", v)
    t.check("with the clash in the calendar", v and [c["title"] for c in v["clashes"] or []] == ["Budget review"], v)
    st, r, _ = a.req("POST", f"/api/messages/{inv['id']}/invite", {"answer": "accepted"})
    raw = t.wait(lambda: (lambda x: x if not x.startswith("0") else None)(bobs("Accepted: Lab tour")), 30, 3) or ""
    raw1 = raw.replace("\r\n ", "").replace("=\n", "").replace("=3D", "=")
    t.check("accepting tells the organizer", st == 200 and "METHOD:REPLY" in raw1 and "PARTSTAT=ACCEPTED" in raw1 and "UID:two@inv.test" in raw1
            and "method=" in raw1.lower(), raw[-1500:])
    t.check("the answer is remembered", a.req("GET", f"/api/messages/{inv['id']}/invite")[1]["invite"]["answer"] == "accepted")
    st, r, _ = a.req("POST", f"/api/messages/{inv['id']}/invite", {"answer": "declined"})
    t.check("declining takes it out of the calendar", st == 200 and not cal("Lab tour"), r)
    a.req("POST", f"/api/messages/{inv['id']}/invite", {"answer": "tentative"})
    t.check("and Maybe puts it back", len(cal("Lab tour")) == 1)

    # ---------------------------------------------------------------- conversations
    job.update(3, message="conversations")
    t.wait(lambda: find("Paint colours"), 60, 3)
    ms = [m for m in a.req("GET", "/api/messages?folder=inbox&threads=1&limit=200")[1]["messages"] if "Paint" in m["subject"]]
    t.check("a conversation is one row", len(ms) == 1 and ms[0]["thread"]["count"] == 3 and len(ms[0]["thread"]["ids"]) == 3
            and ms[0]["snippet"] is not None, ms)
    newest = [m for m in a.req("GET", "/api/messages?folder=inbox&limit=200")[1]["messages"] if "Paint" in m["subject"]]
    t.check("standing for its newest mail", ms and ms[0]["id"] == newest[0]["id"] and not ms[0]["seen"], newest)
    a.req("POST", "/api/send", {"account_id": ACCT, "to": "bob@test.local", "subject": "Re: Paint colours", "html": "<p>Navy.</p>", "reply_to_id": ms[0]["id"]})
    def whole():
        x = a.req("GET", f"/api/messages/{ms[0]['id']}/thread")[1]["messages"]
        return x if len(x) == 4 else None
    conv = t.wait(whole, 120, 4)
    t.check("with alice's own answer, oldest first", conv and [m["folder_special"] for m in conv] == ["inbox"] * 3 + ["sent"]
            and conv[0]["subject"] == "Paint colours", conv or a.req("GET", f"/api/messages/{ms[0]['id']}/thread")[1])
    seen, page, before = [], 0, ""
    while page < 40:
        r = a.req("GET", f"/api/messages?folder=inbox&threads=1&limit=4{before}")[1]
        seen += [m["id"] for m in r["messages"]]
        if not r["more"]:
            break
        last = r["messages"][-1]
        before, page = f"&before_date={last['date']}&before_id={last['id']}", page + 1
    alln = [m["id"] for m in a.req("GET", "/api/messages?folder=inbox&threads=1&limit=200")[1]["messages"]]
    t.check("pages have each conversation once", seen == alln, (len(seen), len(alln)))

    # ---------------------------------------------------------------- unsubscribe, search
    job.update(4, message="unsubscribe and search")
    news = find("Weekly deals")
    full = a.req("GET", f"/api/messages/{news['id']}")[1]
    t.check("a newsletter offers Unsubscribe", full.get("unsubscribe", {}).get("how") == "mail", full.get("unsubscribe"))
    st, r, _ = a.req("POST", f"/api/messages/{news['id']}/unsubscribe", {})
    t.check("which writes to the list", st == 200 and (t.wait(lambda: bobs("leave list 42").startswith("1"), 30, 3)), r)
    t.check("and is remembered", bool(a.req("GET", f"/api/messages/{news['id']}")[1]["unsubscribe"]["done"]))
    odd = find("Odd list")
    st, r, _ = a.req("POST", f"/api/messages/{odd['id']}/unsubscribe", {})
    t.check("an address inside this network is refused", st == 502 and "public" in r["error"], r)

    def hits(q):
        return [m["subject"] for m in a.req("GET", "/api/search?" + q)[1]["messages"]]
    t.check("search by sender alone", hits("from=deals.test") and set(hits("from=deals.test")) == {"Weekly deals", "Odd list"}, hits("from=deals.test"))
    t.check("typed the same way", hits("q=from%3Anews%40deals.test%20deals") == ["Weekly deals"], hits("q=from%3Anews%40deals.test%20deals"))
    t.check("text with an attachment", set(hits("q=Lab%20tour&attachment=1")) >= {"Lab tour"} and "Weekly deals" not in hits("attachment=1"), hits("q=Lab%20tour&attachment=1"))
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    t.check("by date", hits(f"from=deals.test&after={tomorrow}") == [] and len(hits(f"from=deals.test&before={tomorrow}")) == 2)
    t.check("a wrong date says so", a.req("GET", "/api/search?after=soon")[0] == 400)

    # ---------------------------------------------------------------- a later mail changes an event
    job.update(5, message="changed events")
    d1, d2 = day + dt.timedelta(days=1), day + dt.timedelta(days=2)
    def words(x):
        return f"{x:%A}, {x:%B} {x.day}"
    remote(f'''
import smtplib, time
from email.message import EmailMessage
from email.utils import formatdate
s = smtplib.SMTP("172.17.0.1", 3025)
m = EmailMessage(); m["From"] = "Carla Tester <carla@test.local>"; m["To"] = "alice@test.local"; m["Subject"] = "Sensor project meeting"
m["Date"] = formatdate(time.time(), localtime=True); m["Message-ID"] = "<mv1@move.test>"
m.set_content("Hi Alice,\\n\\nLet's have our sensor project meeting on {words(d1)} from 2:00 to 3:00 PM in Room 12.\\n\\nBob")
s.send_message(m)
''')
    first = t.wait(lambda: cal("sensor"), 180, 5)
    t.check("a meeting is added", first and len(first) == 1, first)
    time.sleep(2)
    remote(f'''
import smtplib, time
from email.message import EmailMessage
from email.utils import formatdate
s = smtplib.SMTP("172.17.0.1", 3025)
m = EmailMessage(); m["From"] = "Carla Tester <carla@test.local>"; m["To"] = "alice@test.local"; m["Subject"] = "Re: Sensor project meeting"
m["Date"] = formatdate(time.time(), localtime=True); m["Message-ID"] = "<mv2@move.test>"; m["References"] = "<mv1@move.test>"; m["In-Reply-To"] = "<mv1@move.test>"
m.set_content("Hi Alice,\\n\\nSorry, something came up. Can we move the sensor project meeting to {words(d2)}, 10:00 to 11:00 AM instead? Same room.\\n\\nBob")
s.send_message(m)
''')
    def moved():
        e = cal("sensor")
        return e if any(x.get("change") for x in e) else None
    now2 = t.wait(moved, 180, 5)
    got = now2 or cal("sensor")
    t.check("a later mail moves it to the other day", len(got) == 1 and dt.datetime.fromtimestamp(got[0]["start"]).date() == d2, got)
    got = got or [{}]
    t.check("and says what changed", bool(got[0].get("change")) and "→" in got[0]["change"], got)
    if got[0].get("change"):
        st, r, _ = a.req("POST", f"/api/calendar/events/{got[0]['id']}/revert", {})
        e = cal("sensor")
        t.check("Undo puts the old time back", st == 200 and len(e) == 1 and e[0]["start"] == first[0]["start"] and not e[0]["change"], (r, e))

    # ---------------------------------------------------------------- trips
    job.update(6, message="trips")
    def fl(code, num, frm, to, dep, arr, term=""):
        return ('{"@context":"http://schema.org","@type":"FlightReservation","reservationNumber":"QWX7RT","reservationStatus":"http://schema.org/ReservationConfirmed",'
                f'"airplaneSeat":"31K","reservationFor":{{"@type":"Flight","flightNumber":"{num}","airline":{{"iataCode":"{code}"}},'
                f'"departureAirport":{{"iataCode":"{frm}"}},"arrivalAirport":{{"iataCode":"{to}"}},"departureTime":"{dep}","arrivalTime":"{arr}"{term}}}}}')
    d3 = day + dt.timedelta(days=20)
    n = d3 + dt.timedelta(days=1)
    back = d3 + dt.timedelta(days=12)
    legs = ",".join([fl("ZZ", "800", "ORD", "HKG", f"{d3}T13:00:00", f"{n}T18:10:00", ',"departureTerminal":"5"'),
                     fl("ZZ", "986", "HKG", "TFU", f"{n}T20:05:00", f"{n}T22:50:00"),
                     fl("ZZ", "987", "TFU", "ORD", f"{back}T09:00:00", f"{back}T10:30:00")])
    hotel = ('{"@context":"http://schema.org","@type":"LodgingReservation","reservationNumber":"H4471902","reservationFor":{"@type":"LodgingBusiness","name":"Lotus Hotel"},'
             f'"checkinDate":"{n}","checkoutDate":"{n + dt.timedelta(days=3)}"}}')
    remote(f'''
import smtplib, time
from email.message import EmailMessage
from email.utils import formatdate
s = smtplib.SMTP("172.17.0.1", 3025)
for i, (sub, js) in enumerate([("Your itinerary", {('[' + legs + ']')!r}), ("Hotel booking", {hotel!r})]):
    m = EmailMessage(); m["From"] = "Travel <travel@air.test>"; m["To"] = "alice@test.local"; m["Subject"] = sub
    m["Date"] = formatdate(time.time(), localtime=True); m["Message-ID"] = "<tr%d@trip.test>" % i
    m.set_content("Confirmed."); m.add_alternative('<html><body><script type="application/ld+json">' + js + '</script>Confirmed.</body></html>', subtype="html")
    s.send_message(m)
''')
    trip = t.wait(lambda: next((x for x in a.req("GET", "/api/trips")[1]["trips"] if len(x["items"]) == 4), None), 180, 5)
    t.check("flights and hotel make one trip", trip and trip["title"] == "Trip to Chengdu", trip or a.req("GET", "/api/trips")[1])
    if trip:
        f1, f2 = [i for i in trip["items"] if i["kind"] == "flight"][:2]
        t.check("each time on its own airport's clock", f1["starts"]["time"] == "13:00" and f1["ends"]["time"] == "18:10" and
                f1["ends"]["date"] == n.isoformat() and f2["ends"]["time"] == "22:50", f1)
        t.check("with terminal, seat, code and connection", f1["terminal"] == "5" and f1["seat"] == "31K" and f1["confirmation"] == "QWX7RT"
                and f2.get("layover") == 115, (f1, f2))
        ts = dt.datetime.combine(d3, dt.time()).timestamp()
        ev = a.req("GET", f"/api/calendar/view?start={ts}&end={ts + 3 * 86400}")[1]["events"]
        t.check("the calendar has the local times too", any((e.get("flight") or {}).get("arrives", {}).get("time") == "22:50" for e in ev), ev)
    job.update(7, message="done")

bad = [r for r in t.results if not r[1]] if t.results and isinstance(t.results[0], tuple) else [r for r in t.results if not r]
print(f"{len(t.results) - len(bad)}/{len(t.results)} passed")
sys.exit(bool(bad))
