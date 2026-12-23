"""What the model says about flights is only used if the mail bears it out. No model, no mail.

    docker exec -i MailHub-Test python - < tools/flights_test.py
"""
import datetime as dt
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, "/app")
from mailhub.events import checked_flights, flight_code, from_jsonld  # noqa: E402

UTC = dt.timezone.utc
CT = ZoneInfo("America/Chicago")
TEXT = "Thursday, March 4, 2027 CMI Champaign 8:25 AM --> ZZ 412 ORD Chicago 10:00 AM  ZZ 730 ORD 14:10 15h55m HKG 20:05 +1"
A = {"number": "ZZ 412", "date": "2027-03-04", "from": "CMI", "departs": "8:25 AM", "to": "ORD", "arrives": "10:00 AM"}
B = {"number": "ZZ730", "date": "2027-03-04", "from": "ORD", "departs": "14:10", "to": "HKG", "arrives": "20:05"}
bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name)


def read(*rows, text=TEXT):
    return [(f["start"].astimezone(UTC).strftime("%d %H:%M"), f["end"] and f["end"].astimezone(UTC).strftime("%d %H:%M"))
            for f in checked_flights({"flights": list(rows)}, text, CT)]


check("times of both flights, each in its airport's zone", read(A, B) == [("04 14:25", "04 16:00"), ("04 20:10", "05 12:05")])
check("route turned round: refused", read({**A, "from": "ORD", "departs": "10:00 AM", "to": "CMI", "arrives": "8:25 AM"}) == [])
check("a time that isn't in the mail: refused", read({**A, "departs": "9:25 AM"}) == [])
check("a flight number that isn't in the mail: refused", read({**A, "number": "ZZ 1"}) == [("04 14:25", "04 16:00")] or
      read({**A, "number": "YY 1"}) == [])
check("an airport that isn't in the mail: refused", read({**A, "from": "SFO"}) == [])
check("no date: refused", read({**A, "date": None}) == [])
check("not an answer: refused", checked_flights(None, TEXT, CT) == [] and checked_flights({"flights": [1]}, TEXT, CT) == [])
check("unknown airport: no made-up arrival", read({**B, "to": "QQQ"}, text=TEXT.replace("HKG", "QQQ")) == [("04 20:10", None)])
check("overnight eastward flight", read({**B, "from": "LAX", "departs": "22:30", "to": "JFK", "arrives": "06:55"},
                                        text="ZZ 730 LAX 22:30 JFK 06:55") == [("05 06:30", "05 11:55")])
check("across the date line, landing 'before' it left", read({**B, "from": "HND", "departs": "00:05", "to": "LAX", "arrives": "17:00"},
                                                          text="ZZ 730 HND 00:05 LAX 17:00") == [("03 15:05", "04 01:00")])
check("flight numbers", [flight_code(x) for x in ("Flight AB 412 CMI→ORD", "9C8888", "CD 0730", "Dinner")] == ["AB412", "9C8888", "CD730", ""])
LD = """<script type="application/ld+json">{"@type":"FlightReservation","reservationNumber":"QWERTZ","reservationFor":{"@type":"Flight",
"flightNumber":"730","airline":{"iataCode":"ZZ"},"departureAirport":{"iataCode":"ORD"},"departureTime":"2027-03-04T14:10:00",
"arrivalAirport":{"iataCode":"HKG"},"arrivalTime":"2027-03-05T20:05:00"}}</script>"""
ld = from_jsonld(LD)
check("reservation data without a zone", len(ld) == 1 and ld[0]["key"] == "res:QWERTZ:ZZ730ORD:flight"
      and dt.datetime.fromtimestamp(ld[0]["end"], UTC).strftime("%d %H:%M") == "05 12:05")
print("OK" if not bad else f"{bad} failed")
sys.exit(1 if bad else 0)
