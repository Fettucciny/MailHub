"""Checks of the 2026-12-15 features on the TEST instance (MailHub-Test :8795 + GreenMail + a throwaway Radicale), never
real mail: address suggestions, Send later (8:00 next business day in the recipient's zone, cancel, sending on time)
and the Calendar view (read with repeating events, add, delete, and refusing calendars that aren't the user's).

    bash tools/test_reset.sh && python tools/api_test.py && python tools/features_test.py
Reports progress to DeskWidget's Computation window.
"""
import datetime as dt
import os
import sys
import time

import subprocess

# the client, check/wait and remote() (Python in the test container, GreenMail as `c`) come from spam_test.py
L = {"__file__": __file__}
exec(open(os.path.join(os.path.dirname(__file__), "spam_test.py"), encoding="utf-8").read().split("a = t.Client()")[0], L)
t, remote, Progress = L["t"], L["remote"], L["Progress"]


def ssh(cmd: str) -> str:
    p = subprocess.run(L["SSH"] + [cmd], capture_output=True, text=True, timeout=300)
    return (p.stdout + p.stderr).strip()


a = t.Client()
st, r, _ = a.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
t.check("login", st == 200, r)
ACCT = a.req("GET", "/api/folders")[1][0]["id"]

with Progress("MailHub feature tests", total=5, unit="parts") as job:
    # ---------------------------------------------------------------- 1. address suggestions
    job.update(0, message="address suggestions")
    remote('''
m = mail("Jane Smithson <jane.smithson@uni.test>", "Project notes", "Notes attached.")
del m["Date"]; m["Date"] = "Mon, 14 Dec 2026 21:30:00 +0800"
c.append("INBOX", m.as_bytes())
''')
    hits = t.wait(lambda: a.req("GET", "/api/contacts?q=jane%20smi")[1]["people"], 150, 5)  # new mail: within a minute
    t.check("suggests a sender by first name and part of the last", hits and hits[0]["email"] == "jane.smithson@uni.test", hits)
    bob = a.req("GET", "/api/contacts?q=bo")[1]["people"]
    t.check("suggests someone alice wrote to (from Sent)", bob and bob[0]["email"] == "bob@test.local" and bob[0]["wrote"], bob)
    own = a.req("GET", "/api/contacts?q=alice")[1]["people"]
    t.check("never suggests alice's own address", all(p["email"] != "alice@test.local" for p in own), own)

    # ---------------------------------------------------------------- 2. send later
    job.update(1, message="send later")
    # the cached body is what carries the sender's Date header: wait for it
    sug = t.wait(lambda: (lambda r: r if r["basis"] == "theirs" else None)(
        a.req("GET", "/api/send/suggest?to=Jane%20%3Cjane.smithson%40uni.test%3E&tz=-360")[1]), 120, 5)
    when = dt.datetime.fromtimestamp(sug["send_at"], dt.timezone(dt.timedelta(hours=8))) if sug else None
    t.check("their zone comes from their mail (+08:00)", sug and sug["offset_min"] == 480, sug)
    t.check("8:00 on a weekday after today, their time", when and when.hour == 8 and when.minute == 0 and when.weekday() < 5
            and when.date() > dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date(), when)
    nobody = a.req("GET", "/api/send/suggest?to=stranger%40nowhere.test&tz=-360")[1]
    t.check("with no mail from them it uses alice's zone", nobody["basis"] == "yours" and nobody["offset_min"] == -360, nobody)

    acct = ACCT
    st, r, _ = a.req("POST", "/api/send", {"account_id": acct, "to": "bob@test.local", "subject": "Later test A",
                                           "html": "<p>sent by the scheduler</p>", "send_at": time.time() + 40})
    t.check("send later is accepted", st == 200 and r.get("scheduled"), r)
    st, r2, _ = a.req("POST", "/api/send", {"account_id": acct, "to": "bob@test.local", "subject": "Later test B",
                                            "html": "<p>cancelled</p>", "send_at": time.time() + 3600})
    lst = a.req("GET", "/api/scheduled")[1]["scheduled"]
    t.check("both are listed as waiting", sorted(x["subject"] for x in lst if x["status"] == "waiting") == ["Later test A", "Later test B"], lst)
    st, _, _ = a.req("POST", f"/api/scheduled/{r2['scheduled']}/cancel")
    t.check("cancel", st == 200 and all(x["id"] != r2["scheduled"] for x in a.req("GET", "/api/scheduled")[1]["scheduled"]))
    st, _, _ = a.req("POST", f"/api/scheduled/{r2['scheduled']}/cancel")
    t.check("cancelling again is refused", st == 409)
    got = t.wait(lambda: [x for x in a.req("GET", "/api/scheduled")[1]["scheduled"] if x["id"] == r["scheduled"] and x["status"] == "sent"], 150, 5)
    t.check("sent when its time came", got, a.req("GET", "/api/scheduled")[1])
    bob_has = remote('''
b = imapclient.IMAPClient("172.17.0.1", port=3993, ssl=True, ssl_context=ctx); b.login("bob@test.local", "bobpw123")
b.select_folder("INBOX")
print(sorted(d[b"ENVELOPE"].subject.decode() for d in b.fetch(b.search(["SUBJECT", "Later test"]), ["ENVELOPE"]).values()))
''')
    t.check("bob got A and not the cancelled B", bob_has == "['Later test A']", bob_has)

    # ---------------------------------------------------------------- 3. calendar view
    job.update(2, message="calendar view (Radicale)")
    print(ssh("docker rm -f MailHub-TestCal >/dev/null 2>&1; docker run -d --name MailHub-TestCal --net=bridge "
              "-l net.unraid.docker.icon=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons/mailhub-testcal.png "
              "-p 172.17.0.1:5232:5232 -e RADICALE_CONFIG=/etc/radicale/config tomsquest/docker-radicale:latest >/dev/null "
              "&& sleep 6 && docker exec MailHub-TestCal sh -c 'printf \"[auth]\\ntype = none\\n[server]\\nhosts = 0.0.0.0:5232\\n"
              "[storage]\\nfilesystem_folder = /data/collections\\n\" > /config/config' && docker restart MailHub-TestCal "
              ">/dev/null && sleep 5 && echo caldav up").strip())
    v = a.req("GET", "/api/calendar/view?start=0&end=86400")[1]
    t.check("not connected yet: says so", v.get("connected") is False, v)
    creds = {"server": "http://172.17.0.1:5232/", "username": "alice", "password": "anything"}
    st, r, _ = a.req("POST", "/api/calendar", {**creds, "create_name": "From Mail"})
    t.check("connect a calendar", st == 200, r)
    mon = dt.date.today() + dt.timedelta(days=7 - dt.date.today().weekday())  # next Monday
    t0 = time.mktime((mon - dt.timedelta(days=1)).timetuple())
    t1 = t0 + 22 * 86400
    v = a.req("GET", f"/api/calendar/view?start={t0}&end={t1}")[1]
    cal = next((c for c in v["calendars"] if c["name"] == "From Mail"), None)
    t.check("lists the calendar, as the default", cal and cal["default"], v)
    s = dt.datetime.combine(mon, dt.time(14, 0)).timestamp()
    st, r, _ = a.req("POST", "/api/calendar/view/events", {"calendar": cal["url"], "title": "Dentist", "start": s, "end": s + 3600,
                                                            "location": "Main St", "notes": "bring card", "alert": "30"})
    t.check("add a timed event", st == 200 and r.get("href"), r)
    st, r2, _ = a.req("POST", "/api/calendar/view/events", {"calendar": cal["url"], "title": "Trip", "all_day": True,
                                                             "start_date": str(mon + dt.timedelta(days=1)), "end_date": str(mon + dt.timedelta(days=2))})
    t.check("add an all-day event over two days", st == 200, r2)
    st, bad, _ = a.req("POST", "/api/calendar/view/events", {"calendar": "http://evil.test/cal/", "title": "x", "start": s, "end": s + 60})
    t.check("refuses a calendar that isn't alice's", st == 400, bad)
    st, bad, _ = a.req("POST", "/api/calendar/view/events", {"calendar": cal["url"], "title": "x", "start": s, "end": s - 60})
    t.check("refuses an event that ends before it starts", st == 400, bad)
    # a weekly event written by another app: 3 times, the 2nd cancelled (EXDATE), the 3rd moved to 11:00
    d1, d2, d3 = (mon + dt.timedelta(days=7 * i) for i in range(3))
    ics = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN",
        "BEGIN:VEVENT", "UID:weekly-1@test", "DTSTAMP:20261201T000000Z", f"DTSTART;TZID=America/Chicago:{d1:%Y%m%d}T090000",
        f"DTEND;TZID=America/Chicago:{d1:%Y%m%d}T093000", "RRULE:FREQ=WEEKLY;COUNT=3", f"EXDATE;TZID=America/Chicago:{d2:%Y%m%d}T090000",
        "SUMMARY:Standup", "END:VEVENT",
        "BEGIN:VEVENT", "UID:weekly-1@test", "DTSTAMP:20261201T000000Z", f"RECURRENCE-ID;TZID=America/Chicago:{d3:%Y%m%d}T090000",
        f"DTSTART;TZID=America/Chicago:{d3:%Y%m%d}T110000", f"DTEND;TZID=America/Chicago:{d3:%Y%m%d}T113000",
        "SUMMARY:Standup (moved)", "END:VEVENT", "END:VCALENDAR", ""])
    out = remote(f'''
import urllib.request
r = urllib.request.Request({cal["url"]!r} + "weekly-1.ics", data={ics!r}.encode(), method="PUT", headers={{"Content-Type": "text/calendar"}})
print(urllib.request.urlopen(r).status)
''')
    t.check("(a repeating event is written by another app)", out in ("201", "204"), out)
    v = a.req("GET", f"/api/calendar/view?start={t0}&end={t1}")[1]
    by = {}
    for e in v["events"]:
        by.setdefault(e["title"], []).append(e)
    chi = __import__("zoneinfo").ZoneInfo("America/Chicago")
    st_times = [dt.datetime.fromtimestamp(x, chi).strftime("%Y-%m-%d %H:%M")
                for x in sorted(e["start"] for e in by.get("Standup", []) + by.get("Standup (moved)", []))]
    t.check("repeating event: skips the cancelled one and moves the changed one",
            st_times == [f"{d1:%Y-%m-%d} 09:00", f"{d3:%Y-%m-%d} 11:00"], st_times)
    dent = by.get("Dentist", [{}])[0]
    t.check("timed event reads back with its place and notes", dent.get("start") == s and dent.get("location") == "Main St"
            and dent.get("notes") == "bring card", dent)
    trip = by.get("Trip", [{}])[0]
    t.check("all-day event spans both days", trip.get("all_day") and trip.get("start_date") == str(mon + dt.timedelta(days=1))
            and trip.get("end_date") == str(mon + dt.timedelta(days=3)), trip)
    st, bad, _ = a.req("POST", "/api/calendar/view/delete", {"href": "http://evil.test/cal/x.ics"})
    t.check("refuses to delete outside alice's calendars", st == 400, bad)
    st, _, _ = a.req("POST", "/api/calendar/view/delete", {"href": dent["href"]})
    v = a.req("GET", f"/api/calendar/view?start={t0}&end={t1}")[1]
    t.check("delete", st == 200 and not any(e["title"] == "Dentist" for e in v["events"]), v["events"])

    # ---------------------------------------------------------------- 4. Outlook on the PC, relayed
    job.update(3, message="relay: directory and free/busy")
    import threading
    v = a.req("GET", "/api/directory?q=smith")[1]
    t.check("no PC polling: directory says offline", v["online"] is False and v["people"] == [], v)
    st, v, _ = a.req("GET", f"/api/freebusy?emails=jane%40uni.test&start={time.time()}")
    t.check("no PC polling: free/busy says Outlook isn't connected", st == 503 and "Outlook" in v.get("error", ""), v)
    DIR = [{"name": "Jane Smithson", "email": "jsmith@uni.test", "info": "Lecturer · Physics"}]
    asked = []

    def fake_pc(stop):
        """Stands in for DeskWidget: answers as Outlook would (made-up people only)."""
        pc = t.Client()
        pc.req("POST", "/api/login", {"username": "alice", "password": "alice-mailhub-1"})
        while not stop.is_set():
            st, r, _ = pc.req("GET", "/api/relay/next?wait=3")
            for j in (r or {}).get("jobs", []):
                asked.append(j["kind"])
                if j["kind"] == "directory":
                    res = [p for p in DIR if j["args"]["q"].split()[0] in p["name"].lower()]
                    pc.req("POST", "/api/relay/answer", {"id": j["id"], "result": res})
                elif j["args"]["emails"] == ["broken@uni.test"]:
                    pc.req("POST", "/api/relay/answer", {"id": j["id"], "error": "Outlook isn't answering"})
                else:
                    day0 = j["args"]["start"] // 86400 * 86400
                    ppl = {e: ({"slots": "0" * 18 + "22" + "0" * 28} if e == "jsmith@uni.test" else {"error": "Outlook can't see their calendar"})
                           for e in j["args"]["emails"]}
                    pc.req("POST", "/api/relay/answer", {"id": j["id"], "result": {"start": day0, "minutes": 30, "people": ppl}})

    stop = threading.Event()
    th = threading.Thread(target=fake_pc, args=(stop,), daemon=True)
    th.start()
    time.sleep(1.5)
    v = a.req("GET", "/api/directory?q=jane")[1]
    t.check("directory answered by the PC", v["online"] and [p["email"] for p in v["people"]] == ["jsmith@uni.test"], v)
    n = len(asked)
    a.req("GET", "/api/directory?q=jane")
    t.check("the same search again comes from the cache", len(asked) == n, asked)
    st, v, _ = a.req("GET", f"/api/freebusy?emails=Jane%20%3Cjsmith%40uni.test%3E,%20out%40else.test&start={time.time()}&days=3")
    t.check("free/busy answered by the PC", st == 200 and v["people"]["jsmith@uni.test"]["slots"][18:20] == "22"
            and "error" in v["people"]["out@else.test"], v)
    st, v, _ = a.req("GET", f"/api/freebusy?emails=broken%40uni.test&start={time.time()}")
    t.check("an Outlook error comes back as one", st == 502 and "isn't answering" in v.get("error", ""), v)
    # bob can't read alice's questions or answer them
    b = t.Client()
    b.req("POST", "/api/login", {"username": "bob", "password": "bob-mailhub-1"})
    st, v, _ = b.req("GET", "/api/relay/next?wait=1")
    t.check("bob's poll gets none of alice's questions", st == 200 and v["jobs"] == [], v)
    st, v, _ = b.req("POST", "/api/relay/answer", {"id": 1, "result": []})
    t.check("bob can't answer alice's question", st == 200 and v["ok"] is False, v)
    v = b.req("GET", "/api/directory?q=jane")[1]
    t.check("alice's PC doesn't answer bob", v["online"] is False, v)
    st, v, _ = a.req("GET", "/api/freebusy?start=1")
    t.check("free/busy without addresses is refused", st == 400)
    stop.set()
    th.join(10)

    job.update(4, message="done")  # MailHub-TestCal stays (tools/drive.sh's calendar scenes use it)

failed = [n for n, ok in t.results if not ok]
print(f"\n{len(t.results) - len(failed)}/{len(t.results)} passed" + (f"; failed: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
