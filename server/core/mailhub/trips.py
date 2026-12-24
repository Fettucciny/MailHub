"""Trips: the flights, trains, hotels and other bookings the calendar agent found, as itineraries.

Every time is the wall clock of the place it happens in. Bookings belong together when they share a confirmation
code, follow each other within two days, or lead back from where the last one ended.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from zoneinfo import ZoneInfo

from .airports import airport_tz, city
from .events import LOCAL_TZ, flight_code

TRAVEL = ("flight", "train", "bus", "hotel")
WITH = TRAVEL + ("car", "restaurant", "event")
GAP_S = 2 * 86400
RETURN_S = 60 * 86400


def details(r) -> dict:
    """What is known of a booking; events from before details were kept: from the title and key."""
    d = json.loads(r["details"]) if r["details"] else {}
    if r["kind"] == "flight":
        m = re.search(r"\b([A-Z]{3})\s*(?:→|->|–|-| to )\s*([A-Z]{3})\b", r["title"] or "")
        if m:
            d.setdefault("from", m[1])
            d.setdefault("to", m[2])
        d.setdefault("code", flight_code(re.sub(r"\b[A-Z]{3}\b", " ", r["title"] or "")))
    if not d.get("confirmation"):
        part = (r["key"] or "").split(":")
        if len(part) > 2 and part[0] in ("llm", "res") and re.fullmatch(r"(?=.*[A-Z])[A-Z0-9]{5,8}", part[1]):
            d["confirmation"] = part[1]
    return d


def _zone(name) -> ZoneInfo:
    try:
        return ZoneInfo(name) if name else LOCAL_TZ
    except Exception:  # noqa: BLE001
        return LOCAL_TZ


def _wall(ts, tz) -> dict | None:
    if not ts:
        return None
    d = dt.datetime.fromtimestamp(ts, tz)
    z = d.strftime("%Z")
    return {"date": d.date().isoformat(), "time": f"{d:%H:%M}",
            "zone": z if z.isalpha() else "UTC" + re.sub(r"^([+-])0?(\d+?)(?:00|:?(\d\d))?$", r"\1\2", d.strftime("%z")[:3])}


def flight_times(r) -> dict | None:
    """Departure and arrival of a flight on the clocks of its two airports."""
    if r["kind"] != "flight" or r["all_day"]:
        return None
    d = details(r)
    a, b = airport_tz(d.get("from")), airport_tz(d.get("to"))
    if not a or not b:
        return None
    return {"from": d["from"], "to": d["to"], "departs": _wall(r["start"], a), "arrives": _wall(r["end"], b),
            "terminal": d.get("terminal"), "arrival_terminal": d.get("arrival_terminal")}


def item(r) -> dict:
    d = details(r)
    tz = airport_tz(d.get("from")) if r["kind"] == "flight" else None
    to = airport_tz(d.get("to")) if r["kind"] == "flight" else None
    tz = tz or _zone(d.get("tz"))
    end = r["end"]
    if r["all_day"] and end:
        end -= 1 if r["kind"] != "hotel" else 0   # all-day ends are the day after; a hotel's is the check-out day
    return {"id": r["id"], "message_id": r["message_id"], "kind": r["kind"], "title": r["title"], "all_day": bool(r["all_day"]),
            "start": r["start"], "end": r["end"], "starts": _wall(r["start"], tz), "ends": _wall(end, to or tz),
            "location": r["location"] or "", "code": re.sub(r"^(..)", r"\1 ", d.get("code") or ""), "from": d.get("from"),
            "to": d.get("to"), "from_city": city(d.get("from")), "to_city": city(d.get("to")), "seat": d.get("seat"),
            "terminal": d.get("terminal"), "arrival_terminal": d.get("arrival_terminal"), "gate": d.get("gate"),
            "confirmation": d.get("confirmation"), "changed": bool(r["prev"]),
            # the arrival is an estimate when the mail or the airport's time zone gave none
            "end_known": not (r["kind"] == "flight" and (to is None or d.get("no_end")))}


def trips(db, user_id: int, past_days: float = 60) -> list[dict]:
    now = time.time()
    marks = ",".join("?" * len(WITH))
    rows = db.q(f"SELECT * FROM cal_events WHERE user_id=? AND status='added' AND kind IN ({marks}) AND start>? "
                f"ORDER BY start", (user_id, *WITH, now - (past_days + 60) * 86400))
    groups: list[dict] = []
    for r in (x for x in rows if x["kind"] in TRAVEL):
        it = item(r)
        end = r["end"] or r["start"]
        g = groups[-1] if groups else None
        first = next((i for i in g["items"] if i["from"]), None) if g else None
        last = next((i for i in reversed(g["items"]) if i["to"]), None) if g else None
        away = first and last and last["to"] != first["from"]
        if g and (r["start"] - g["end"] <= GAP_S and not (first and last and not away and it["from"])
                  or it["confirmation"] and any(i["confirmation"] == it["confirmation"] for i in g["items"])
                  or away and it["from"] and it["to"] and it["from"] == last["to"] and r["start"] - g["end"] <= RETURN_S):
            g["items"].append(it)
            g["end"] = max(g["end"], end)
        else:
            groups.append({"items": [it], "start": r["start"], "end": end})
    for r in (x for x in rows if x["kind"] not in TRAVEL):   # dinners and tickets during a trip
        for g in groups:
            if g["start"] <= r["start"] <= g["end"] + 86400:
                g["items"].append(item(r))
                break
    out = []
    for g in groups:
        if g["end"] < now - past_days * 86400:
            continue
        g["items"].sort(key=lambda i: i["start"] + (86399 if i["all_day"] else 0))   # a hotel night after that day's flights
        moves = [i for i in g["items"] if i["from"] and i["to"]]
        for a, b in zip(moves, moves[1:]):
            if a["to"] == b["from"] and a["end_known"] and 0 < b["start"] - (a["end"] or a["start"]) < 86400:
                b["layover"] = round((b["start"] - a["end"]) / 60)
        out.append({"id": g["items"][0]["id"], "title": _title(g["items"], moves), "start": g["start"], "end": g["end"],
                    "past": g["end"] < now, "first_day": g["items"][0]["starts"]["date"],
                    "last_day": max(i["ends"]["date"] if i["ends"] else i["starts"]["date"] for i in g["items"]),
                    "items": g["items"]})
    return sorted(out, key=lambda t: (t["past"], -t["start"] if t["past"] else t["start"]))


def _title(items: list[dict], moves: list[dict]) -> str:
    if moves:
        home = moves[0]["from"]
        stays = []   # where the longest time passes after an arrival
        for a, b in zip(moves, moves[1:] + [None]):
            if a["to"] != home:
                stays.append(((b["start"] if b else a["start"] + 10 * 365 * 86400) - a["start"], a["to_city"] or a["to"]))
        if stays:
            return "Trip to " + max(stays)[1]
        return moves[0]["title"]
    hotel = next((i for i in items if i["kind"] == "hotel"), None)
    return (hotel or items[0])["title"]
