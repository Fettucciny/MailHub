"""The Calendar view (the user asked 2026-12-15): read the user's CalDAV calendars for a range, and add or delete
events there.

iCloud ignores CalDAV's `expand`, so repeating events come back as their master VEVENT: occurrences are worked out
here (RRULE/RDATE/EXDATE with dateutil, overrides by RECURRENCE-ID). Times without a zone are read in the household's
zone (TZ, as the calendar agent does). Events made here are plain VEVENTs without ORGANIZER/ATTENDEE, so the calendar
server sends nobody anything.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import icalendar
from dateutil import rrule

from .caldav import CalDAV, CalDAVError
from .events import LOCAL_TZ, _esc, _fold
from .trips import flight_times

CALS_TTL_S = 600
MAX_RANGE_S = 62 * 86400
MAX_OCCURRENCES = 500


def _aware(v) -> dt.datetime:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=LOCAL_TZ)
    return dt.datetime(v.year, v.month, v.day, tzinfo=LOCAL_TZ)


def _dates(prop) -> list:
    """Values of an EXDATE/RDATE property (one, or a list of them)."""
    out = []
    for p in prop if isinstance(prop, list) else [prop]:
        out += [d.dt for d in getattr(p, "dts", [])]
    return out


def occurrences(ics: str, start: float, end: float) -> list[dict]:
    """Instances of the events in one calendar object that overlap [start, end)."""
    try:
        cal = icalendar.Calendar.from_ical(ics)
    except ValueError:
        return []
    lo, hi = dt.datetime.fromtimestamp(start, dt.timezone.utc), dt.datetime.fromtimestamp(end, dt.timezone.utc)
    events = [c for c in cal.walk("VEVENT") if c.get("DTSTART") is not None]
    overrides = {_aware(c.get("RECURRENCE-ID").dt).timestamp(): c for c in events if c.get("RECURRENCE-ID")}
    out = []

    def add(c, s, recurring):
        s0 = c.get("DTSTART").dt
        all_day = not isinstance(s0, dt.datetime)
        if c.get("DTEND") is not None:
            length = _aware(c.get("DTEND").dt) - _aware(s0)
        elif c.get("DURATION") is not None:
            length = c.get("DURATION").dt
        else:
            length = dt.timedelta(days=1) if all_day else dt.timedelta(0)
        s = _aware(s)
        e = s + length
        if e <= lo and not (length == dt.timedelta(0) and s >= lo) or s >= hi:
            return
        if str(c.get("STATUS", "")).upper() == "CANCELLED":
            return
        out.append({"uid": str(c.get("UID", "")), "title": str(c.get("SUMMARY", "")) or "(no title)",
                    "location": str(c.get("LOCATION", "")), "notes": str(c.get("DESCRIPTION", ""))[:2000],
                    "all_day": all_day, "start": s.timestamp(), "end": e.timestamp(),
                    "start_date": s.date().isoformat() if all_day else None,
                    "end_date": e.date().isoformat() if all_day else None,
                    "recurring": recurring, "free": str(c.get("TRANSP", "")).upper() == "TRANSPARENT"})

    for c in events:
        if c.get("RECURRENCE-ID"):
            continue
        s0 = c.get("DTSTART").dt
        if c.get("RRULE") is None and c.get("RDATE") is None:
            add(c, s0, False)
            continue
        first = _aware(s0)
        rs = rrule.rruleset()
        if c.get("RRULE") is not None:
            rule = c.get("RRULE").to_ical().decode()
            if "UNTIL=" in rule and "Z" not in rule.split("UNTIL=")[1].split(";")[0] and first.tzinfo:
                # UNTIL given as a date or a floating time: dateutil wants it in DTSTART's zone
                until = rule.split("UNTIL=")[1].split(";")[0]
                u = dt.datetime.strptime(until[:8], "%Y%m%d").replace(hour=23, minute=59, second=59, tzinfo=first.tzinfo)
                rule = rule.replace(f"UNTIL={until}", "UNTIL=" + u.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
            rs.rrule(rrule.rrulestr(rule, dtstart=first, ignoretz=False))
        for d in _dates(c.get("RDATE", [])):
            rs.rdate(_aware(d))
        for d in _dates(c.get("EXDATE", [])):
            rs.exdate(_aware(d))
        lookback = dt.timedelta(days=40)  # long events that began before the range still show
        n = 0
        for s in rs.between(lo - lookback, hi, inc=True):
            n += 1
            if n > MAX_OCCURRENCES:
                break
            ov = overrides.pop(s.timestamp(), None)
            add(ov or c, ov.get("DTSTART").dt if ov else s, True)
    for ov in overrides.values():  # moved instances whose original time is outside the range
        add(ov, ov.get("DTSTART").dt, True)
    return out


def event_ics(ev: dict) -> str:
    """A plain VEVENT for an event the user made in the Calendar view."""
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MailHub//Calendar//EN", "CALSCALE:GREGORIAN",
             "BEGIN:VEVENT", f"UID:{ev['uid']}", f"DTSTAMP:{now}", f"CREATED:{now}"]
    if ev["all_day"]:
        s = dt.date.fromisoformat(ev["start_date"])
        e = dt.date.fromisoformat(ev.get("end_date") or ev["start_date"]) + dt.timedelta(days=1)  # inclusive end in
        lines += [f"DTSTART;VALUE=DATE:{s:%Y%m%d}", f"DTEND;VALUE=DATE:{e:%Y%m%d}"]
    else:
        fmt = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
        lines += [f"DTSTART:{fmt(ev['start'])}", f"DTEND:{fmt(ev['end'])}"]
    lines.append(f"SUMMARY:{_esc(ev['title'])}")
    if ev.get("location"):
        lines.append(f"LOCATION:{_esc(ev['location'])}")
    if ev.get("notes"):
        lines.append(f"DESCRIPTION:{_esc(ev['notes'])}")
    if ev.get("alert"):
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Reminder", f"TRIGGER:-PT{int(ev['alert'])}M", "END:VALARM"]
    lines += ["TRANSP:OPAQUE", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


class CalendarView:
    def __init__(self, app):
        self.app = app
        self._cals: dict[int, tuple[float, list[dict]]] = {}
        self._lock = threading.Lock()

    def client(self, user_id: int) -> CalDAV:
        s = self.app.calendar.settings(user_id)
        if not s or not s["cal_url"]:
            raise KeyError("no calendar connected")
        return self.app.calendar.client(s)

    def calendars(self, user_id: int, fresh: bool = False) -> list[dict]:
        with self._lock:
            hit = self._cals.get(user_id)
        if hit and not fresh and time.time() - hit[0] < CALS_TTL_S:
            return hit[1]
        s = self.app.calendar.settings(user_id)
        cals = self.client(user_id).calendars()
        for c in cals:
            c["default"] = c["url"] == s["cal_url"]
        with self._lock:
            self._cals[user_id] = (time.time(), cals)
        return cals

    def _own_cal(self, user_id: int, url: str) -> dict:
        """One of the user's calendars (so the password is only ever sent to their own calendar server)."""
        for c in self.calendars(user_id):
            if c["url"] == url:
                return c
        for c in self.calendars(user_id, fresh=True):
            if c["url"] == url:
                return c
        raise KeyError("not one of your calendars")

    def range(self, user_id: int, start: float, end: float) -> dict:
        end = min(end, start + MAX_RANGE_S)
        cals = self.calendars(user_id)
        client = self.client(user_id)

        def one(c):
            try:
                objs = client.events(c["url"], start, end, expand=False)
            except CalDAVError as e:
                return c, [], str(e)
            items = []
            for href, etag, ics in objs:
                for o in occurrences(ics, start, end):
                    o.update(href=href, calendar=c["url"])
                    items.append(o)
            return c, items, None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(one, cals))
        # flights the calendar agent added: their times on the clocks of the two airports
        flights = {r["href"]: flight_times(r) for r in self.app.db.q(
            "SELECT * FROM cal_events WHERE user_id=? AND kind='flight' AND status='added'", (user_id,))}
        for _, items, _ in results:
            for e in items:
                f = flights.get(e["href"])
                if f:
                    e["flight"] = f
        return {"calendars": [{"url": c["url"], "name": c["name"], "color": c["color"][:7] if c["color"] else "",
                               "default": c["default"], "error": err} for c, _, err in results],
                "events": sorted((e for _, items, _ in results for e in items), key=lambda e: e["start"])}

    def create(self, user_id: int, ev: dict) -> dict:
        cal = self._own_cal(user_id, ev["calendar"])
        ev = dict(ev, uid=f"{uuid.uuid4()}@mailhub")
        href, _ = self.client(user_id).put(cal["url"], ev["uid"], event_ics(ev))
        return {"href": href, "uid": ev["uid"]}

    def delete(self, user_id: int, href: str) -> None:
        if not any(href.startswith(c["url"]) for c in self.calendars(user_id)):
            raise KeyError("not one of your calendars")
        self.client(user_id).delete(href)
