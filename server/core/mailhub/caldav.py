"""A small CalDAV client (standard library only) for writing events to the user's calendar.

iCloud: https://caldav.icloud.com/ with the Apple ID and an app-specific password. Discovery follows
RFC 6764/4791: current-user-principal -> calendar-home-set -> calendars that hold events.
Events are written as plain VEVENTs without ORGANIZER/ATTENDEE, so the server never sends
invitations or replies to anyone.
"""
from __future__ import annotations

import base64
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ICLOUD = "https://caldav.icloud.com/"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "a": "http://apple.com/ns/ical/"}
TIMEOUT = 40


class CalDAVError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # we follow redirects ourselves (PROPFIND must stay PROPFIND)
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class CalDAV:
    def __init__(self, base: str, username: str, password: str):
        self.base = base if base.endswith("/") else base + "/"
        self.username, self.password = username, password
        self.auth = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()

    def _req(self, method: str, url: str, body: bytes | None = None, headers: dict | None = None,
             ok=(200, 201, 204, 207)) -> tuple[int, bytes, dict]:
        for _ in range(5):
            h = {"Authorization": self.auth, "User-Agent": "MailHub"}
            h.update(headers or {})
            req = urllib.request.Request(url, data=body, method=method, headers=h)
            try:
                with _OPENER.open(req, timeout=TIMEOUT) as r:
                    return r.status, r.read(), dict(r.headers)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 307, 308) and e.headers.get("Location"):
                    url = urllib.parse.urljoin(url, e.headers["Location"])
                    continue
                if e.code in ok:
                    return e.code, e.read(), dict(e.headers)
                if e.code == 401:
                    raise CalDAVError("the calendar server refused the sign-in (check the Apple ID and the "
                                      "app-specific password)") from None
                raise CalDAVError(f"{method} failed: HTTP {e.code}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                raise CalDAVError(f"can't reach the calendar server: {getattr(e, 'reason', e)}") from None
        raise CalDAVError("too many redirects")

    def _propfind(self, url: str, props: str, depth: str = "0") -> list[tuple[str, ET.Element]]:
        body = (f'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                f'xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/"><d:prop>{props}'
                f'</d:prop></d:propfind>').encode()
        _, data, _ = self._req("PROPFIND", url, body, {"Depth": depth, "Content-Type": "application/xml"})
        out = []
        for resp in ET.fromstring(data).findall("d:response", NS):
            href = resp.findtext("d:href", default="", namespaces=NS)
            for ps in resp.findall("d:propstat", NS):
                if "200" in (ps.findtext("d:status", default="", namespaces=NS) or ""):
                    out.append((urllib.parse.urljoin(url, href), ps.find("d:prop", NS)))
        return out

    # -------------------------------------------------------------- discovery
    def calendars(self) -> list[dict]:
        """[{url, name, color}] of calendars that can hold events."""
        principal = None
        for _, prop in self._propfind(self.base, "<d:current-user-principal/>"):
            href = prop.findtext("d:current-user-principal/d:href", default=None, namespaces=NS)
            if href:
                principal = urllib.parse.urljoin(self.base, href)
        if not principal:
            raise CalDAVError("the server didn't say where your calendars are")
        home = None
        for _, prop in self._propfind(principal, "<c:calendar-home-set/>"):
            href = prop.findtext("c:calendar-home-set/d:href", default=None, namespaces=NS)
            if href:
                home = urllib.parse.urljoin(principal, href)
        if not home:
            raise CalDAVError("the server didn't list a calendar home")
        self.home = home
        cals = []
        props = "<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/><a:calendar-color/>"
        for url, prop in self._propfind(home, props, depth="1"):
            if prop.find("d:resourcetype/c:calendar", NS) is None:
                continue
            comps = [c.get("name") for c in prop.findall("c:supported-calendar-component-set/c:comp", NS)]
            if comps and "VEVENT" not in comps:
                continue  # reminders / task lists
            cals.append({"url": url, "name": prop.findtext("d:displayname", default="", namespaces=NS) or url,
                         "color": prop.findtext("a:calendar-color", default="", namespaces=NS)})
        return cals

    def create_calendar(self, name: str) -> str:
        if not getattr(self, "home", None):
            self.calendars()
        url = urllib.parse.urljoin(self.home, f"{uuid.uuid4()}/")
        body = (f'<?xml version="1.0" encoding="utf-8"?><c:mkcalendar xmlns:d="DAV:" '
                f'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop><d:displayname>{_xml(name)}</d:displayname>'
                f'<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                f'</d:prop></d:set></c:mkcalendar>').encode()
        self._req("MKCALENDAR", url, body, {"Content-Type": "application/xml"})
        return url

    # -------------------------------------------------------------- events
    def put(self, cal_url: str, uid: str, ics: str, href: str | None = None) -> tuple[str, str]:
        """Creates or replaces an event; returns (href, etag)."""
        url = href or urllib.parse.urljoin(cal_url if cal_url.endswith("/") else cal_url + "/",
                                           urllib.parse.quote(_safe_name(uid)) + ".ics")
        _, _, hdrs = self._req("PUT", url, ics.encode(), {"Content-Type": "text/calendar; charset=utf-8"})
        return url, hdrs.get("ETag") or hdrs.get("Etag") or ""

    def delete(self, href: str) -> None:
        self._req("DELETE", href, ok=(200, 204, 404, 410))

    def events(self, cal_url: str, start: float, end: float, expand: bool = True) -> list[tuple[str, str, str]]:
        """[(href, etag, ics)] of events overlapping [start, end) (unix times). With `expand` the server returns
        each occurrence of a repeating event as its own VEVENT, in UTC (RFC 4791 9.6.5)."""
        fmt = lambda t: time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))  # noqa: E731
        data_el = (f'<c:calendar-data><c:expand start="{fmt(start)}" end="{fmt(end)}"/></c:calendar-data>'
                   if expand else "<c:calendar-data/>")
        body = (f'<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" '
                f'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/>{data_el}</d:prop>'
                f'<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
                f'<c:time-range start="{fmt(start)}" end="{fmt(end)}"/></c:comp-filter></c:comp-filter></c:filter>'
                f'</c:calendar-query>').encode()
        _, data, _ = self._req("REPORT", cal_url, body, {"Depth": "1", "Content-Type": "application/xml"})
        out = []
        for resp in ET.fromstring(data).findall("d:response", NS):
            href = urllib.parse.urljoin(cal_url, resp.findtext("d:href", default="", namespaces=NS))
            for ps in resp.findall("d:propstat", NS):
                prop = ps.find("d:prop", NS)
                ics = prop.findtext("c:calendar-data", default="", namespaces=NS) if prop is not None else ""
                if ics:
                    out.append((href, prop.findtext("d:getetag", default="", namespaces=NS), ics))
        return out


def _xml(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _safe_name(uid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in uid)[:120]
