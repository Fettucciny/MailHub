"""Answering meeting invitations: Accept, Maybe, Decline (iTIP REPLY, RFC 5546), with what else is in the calendar then.

The answer is a mail to the organizer, in the form Outlook, Google and Apple Calendar read. An account that sends through
Thunderbird can only attach that part as a file, so there the organizer gets a readable mail and may have to
record the answer themselves (`reads` in answer()).
"""
from __future__ import annotations

import datetime as dt
import re
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import icalendar

from . import mime
from .events import LOCAL_TZ, clean_text

SCHEMA = """CREATE TABLE IF NOT EXISTS rsvps (
  user_id INTEGER NOT NULL, uid TEXT NOT NULL, occurrence TEXT NOT NULL DEFAULT '', sequence INTEGER, answer TEXT NOT NULL,
  ts REAL NOT NULL, PRIMARY KEY(user_id, uid, occurrence));"""
ANSWERS = {"accepted": ("ACCEPTED", "Accepted"), "tentative": ("TENTATIVE", "Maybe"), "declined": ("DECLINED", "Declined")}


def _addr(v) -> str:
    return re.sub(r"^mailto:", "", str(v or ""), flags=re.I).strip().lower()


def _when(d) -> dt.datetime:
    if not isinstance(d, dt.datetime):
        return dt.datetime.combine(d, dt.time(), LOCAL_TZ)
    return d if d.tzinfo else d.replace(tzinfo=LOCAL_TZ)


def find(p: mime.Parsed, mine: set[str], account_email: str) -> dict | None:
    """The invitation in a mail that wants an answer from this user, or None."""
    for a in p.attachments:
        if a["type"] != "text/calendar" and not a["name"].lower().endswith(".ics"):
            continue
        try:
            cal = icalendar.Calendar.from_ical(p.part_bytes(a["index"])[0])
            if str(cal.get("METHOD") or "").upper() != "REQUEST":
                continue
            evs = [e for e in cal.walk("VEVENT") if e.get("DTSTART") is not None and e.get("UID")]
            if not evs:
                continue
            ev = next((e for e in evs if not e.get("RECURRENCE-ID")), evs[0])
            organizer = _addr(ev.get("ORGANIZER"))
            if not re.fullmatch(r"[^\s<>,;\"]+@[^\s<>,;\"]+", organizer) or organizer in mine \
                    or str(ev.get("STATUS") or "").upper() == "CANCELLED":
                continue
            att = ev.get("ATTENDEE")
            people = [_addr(x) for x in (att if isinstance(att, list) else [att] if att is not None else [])]
            start = ev.decoded("DTSTART")
            end = ev.decoded("DTEND", None) or (start + ev.decoded("DURATION") if ev.get("DURATION") else None)
            all_day = not isinstance(start, dt.datetime)
            s = _when(start)
            e = _when(end) if end is not None else s + (dt.timedelta(days=1) if all_day else dt.timedelta(hours=1))
            name = getattr(ev.get("ORGANIZER"), "params", {}).get("CN", "")
            rid = ev.get("RECURRENCE-ID")
            return {"event": ev, "uid": str(ev["UID"]), "sequence": int(ev.get("SEQUENCE") or 0),
                    "occurrence": rid.to_ical().decode() if rid is not None else "",
                    "title": clean_text(ev.get("SUMMARY"), 200) or "Meeting",
                    "location": clean_text(ev.get("LOCATION"), 300), "start": s.timestamp(), "end": e.timestamp(),
                    "all_day": all_day, "repeats": ev.get("RRULE") is not None, "organizer": organizer,
                    "organizer_name": clean_text(name, 100).strip("\"'"),
                    "me": next((x for x in people if x in mine), account_email.lower())}
        except Exception:  # noqa: BLE001  a broken invitation is shown as an ordinary mail
            continue
    return None


def answered(db, user_id: int, inv: dict) -> str | None:
    """The answer already given; an update of the meeting (a higher sequence) wants a new one."""
    r = db.one("SELECT sequence, answer FROM rsvps WHERE user_id=? AND uid=? AND occurrence=?",
               (user_id, inv["uid"], inv["occurrence"]))
    return r["answer"] if r and (r["sequence"] or 0) >= inv["sequence"] else None


def clashes(app, user_id: int, inv: dict) -> list[dict]:
    """What else is in the user's calendars at that time (not this meeting itself, nor events marked free)."""
    if inv["all_day"]:
        return []
    out = {}
    for e in app.calview.range(user_id, inv["start"], inv["end"])["events"]:
        if e["all_day"] or e["free"] or e["uid"] == inv["uid"] or e["end"] <= inv["start"] or e["start"] >= inv["end"]:
            continue
        if e["title"].lower() == inv["title"].lower() and abs(e["start"] - inv["start"]) < 120:
            continue   # the same meeting, put there by another calendar program
        out[(e["title"], e["start"])] = {"title": e["title"], "start": e["start"], "end": e["end"]}
    return list(out.values())[:5]


def reply(acct, inv: dict, answer: str, as_file: bool) -> EmailMessage:
    partstat, word = ANSWERS[answer]
    cal, ev, src = icalendar.Calendar(), icalendar.Event(), inv["event"]
    cal.add("prodid", "-//MailHub//Invitations//EN")
    cal.add("version", "2.0")
    cal.add("method", "REPLY")
    for k in ("UID", "SEQUENCE", "RECURRENCE-ID", "DTSTART", "DTEND", "DURATION", "SUMMARY", "LOCATION", "ORGANIZER"):
        if src.get(k) is not None:
            ev[k] = src[k]
    ev.add("dtstamp", dt.datetime.now(dt.timezone.utc))
    me = icalendar.vCalAddress("mailto:" + inv["me"])
    me.params["PARTSTAT"] = icalendar.vText(partstat)
    if acct["name"]:
        me.params["CN"] = icalendar.vText(acct["name"])
    ev["ATTENDEE"] = me
    zones = {getattr(src.get(k), "params", {}).get("TZID") for k in ("DTSTART", "DTEND", "RECURRENCE-ID")} - {None}
    if zones:   # times in UTC: then the reply needs no time zone definitions
        for k in ("DTSTART", "DTEND", "RECURRENCE-ID"):
            if src.get(k) is not None:
                ev[k] = icalendar.vDatetime(_when(src.decoded(k)).astimezone(dt.timezone.utc))
    cal.add_component(ev)
    ics = cal.to_ical().decode()
    m = EmailMessage()
    m["From"] = formataddr((acct["name"] or "", acct["email"]))
    m["To"] = inv["organizer"]
    m["Subject"] = f"{word}: {inv['title']}"
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain=acct["email"].split("@")[-1])
    when = dt.datetime.fromtimestamp(inv["start"], LOCAL_TZ)
    at = f"{when:%A, %B} {when.day}" + ("" if inv["all_day"] else f", {when:%H:%M} ({when:%Z})")
    said = {"accepted": "has accepted", "tentative": "may attend", "declined": "has declined"}[answer]
    m.set_content(f"{acct['name'] or acct['email']} {said}: {inv['title']}\n{at}\n")
    if as_file:
        m.add_attachment(ics.encode(), maintype="text", subtype="calendar", filename="invite.ics", params={"method": "REPLY"})
    else:
        m.add_alternative(ics, subtype="calendar", params={"method": "REPLY"})
    return m


def remember(db, user_id: int, inv: dict, answer: str) -> None:
    db.x("INSERT OR REPLACE INTO rsvps(user_id, uid, occurrence, sequence, answer, ts) VALUES(?,?,?,?,?,?)",
         (user_id, inv["uid"], inv["occurrence"], inv["sequence"], answer, time.time()))
