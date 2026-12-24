"""An event is moved to the weekday its mail names, and only when the mail leaves no doubt. No model, no mail.

    docker exec -i MailHub-Test python - < tools/dates_test.py
"""
import datetime as dt
import sys

sys.path.insert(0, "/app")
from mailhub.events import LOCAL_TZ, date_list, days_off, event_tz, weekdays  # noqa: E402

bad = 0


def check(name, ok):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name)


def off(day, words, mail=None, got=2):   # December 2026: the 4th is a Friday; the mail came on Wednesday the 2nd
    return days_off(dt.datetime(2026, 12, day, 14), words, words if mail is None else mail, dt.datetime(2026, 12, got, 9))


check("a day late", off(5, "this Friday at 2 pm") == -1)
check("a day early", off(8, "next Wed 3pm") == 1)
check("already right", off(4, "this Friday") == 0)
check("Chinese", off(5, "本周五下午两点") == -1 and off(7, "周日") == -1 and off(9, "星期四") == 1)
check("a day of the month is written: kept", all(off(5, w) == 0 for w in (
    "Friday, December 11", "Friday 11 Dec", "Friday the 4th", "Fri 12/4", "12月4日周五", "Friday 2026-12-04")))
check("several weekdays: kept", off(5, "Friday or Monday") == 0)
check("no weekday: kept", off(5, "tomorrow at 4") == 0)
check("counted from another day: kept", off(5, "the day after Friday") == 0)
check("a weekday the mail doesn't have: kept", off(5, "tomorrow (Friday)", "Can we meet tomorrow?") == 0)
check("next week: that week's day", off(17, "Thursday next week") == -7 and off(4, "下周五") == 7 and off(8, "Tuesday next week") == 0)
check("this coming: not a past day", off(3, "this coming Thursday", got=4) == 7 and off(4, "this coming Friday") == 0 and off(3, "Thursday", got=4) == 0)
check("the week after next: only the weekday", off(18, "下下周四") == -1 and off(17, "Thursday next week", "Thursday 3 pm") == 0)
check("next week, said on a Sunday: only the weekday", off(14, "Monday next week", got=6) == 0)
check("not weekdays", weekdays("month, sunny, saturate, 一周, 周末") == set())
text = date_list(dt.datetime(2026, 12, 30, 9))
check("list over the new year", all(x in text for x in (
    "today is Wednesday 2026-12-30", "tomorrow Thursday 2026-12-31", "Next week: Monday 2027-01-04", "Sunday 2027-01-17")))
SH = "Asia/Shanghai"
check("a Chinese mail isn't in China's time by itself", event_tz(SH, "meeting", "下周四下午3点开组会", "pat@lab.example") == LOCAL_TZ)
check("China's time when the mail or its sender says so", all(str(event_tz(SH, *a)) == SH for a in (
    ("meeting", "北京时间周四下午3点开会", "pat@lab.example"), ("meeting", "周四下午3点开会", "pat@lab.example.cn"),
    ("hotel", "入住酒店", "stay@hotel.example"))))
check("other zones are kept", str(event_tz("America/New_York", "meeting", "11 am Eastern", "a@b.example")) == "America/New_York")
print("OK" if not bad else f"{bad} failed")
sys.exit(1 if bad else 0)
