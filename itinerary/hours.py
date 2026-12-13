"""Read Wikivoyage opening-hours text into weekly time windows.

Wikivoyage hours are free text written by many people:

    "Mon-Sat 10AM-5PM, Thu 10AM-8PM, Sun noon-5PM"
    "9AM-5PM daily, last admission 4PM; closed Dec 25"
    "Tue,Thu-Sat 10AM-6PM, Wed 10AM-8:30PM, Sun noon-6PM"

`parse_hours` understands the common shape "<days> <time>-<time>" and returns
`None` ("unknown") for anything it cannot read with confidence, instead of
guessing. Unknown hours put no constraint on the planner, and the app says so.

Deliberately unknown:
- seasonal or month-specific hours ("Apr-Sep 9AM-10PM", "summer"), since we
  do not know the travel date's season rules;
- box-office, performance, service and tour times, which are not visiting hours;
- text that gives separate hours for parts of a place ("Campus: ...; museum: ...",
  "Grounds ..., office ...");
- sunrise/sunset wording and "by appointment";
- one-letter day abbreviations in a range ("T-Sun": Tuesday or Thursday?).

Rules when the text is read:
- A day listed later overrides an earlier one ("Mon-Sat 10-5, Thu 10-8" -> Thu 10-8).
- A time range with no days applies to every day.
- If any days are named, days never named are closed ("Mon-Sat ..." -> Sunday closed).
- "closed <days>" closes those days; "closed <date or holiday>" is ignored.
- "Thu to 8PM" moves that day's closing time; if the day has no single window to extend, the text is unknown.
- "noon" = 12:00, "midnight" = 24:00. A start without AM/PM takes the end's ("1:30-4PM").
"""

from __future__ import annotations

import re
from typing import Optional

# weekday 0 = Monday ... 6 = Sunday -> list of (open, close) in minutes after midnight
WeeklyHours = dict[int, tuple[tuple[int, int], ...]]

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY = r"(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|s|sday|nesday|urday)?|mo|tu|we|th|fr|sa|su"
_DAY_RX = re.compile(rf"\b({_DAY})\b(?:\s*(?:-|to)\s*\b({_DAY})\b)?", re.I)
# A one-letter day in a range ("T-Sun", "M-F") is ambiguous (T = Tue or Thu?), so such text is "unknown".
_ONE_LETTER_DAY_RX = re.compile(rf"(?<![\w:])[mtwfs]\s*-\s*(?:{_DAY}|[mtwfs])\b|\b(?:{_DAY})\s*-\s*[mtwfs](?![\w:])", re.I)
_TIME = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
_RANGE_RX = re.compile(rf"\b{_TIME}\s*(?:-|to)\s*{_TIME}(?![\w:])", re.I)

_UNKNOWN_WORDS = re.compile(
    r"box office|performance|show|worship|mass(?:es)?\b|service|tours? |appointment|vary|varies|"
    r"sunrise|sunset|dawn|dusk|sundown|summer|winter|spring|fall|season|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b|memorial day|labor day|"
    r"office|grounds|rooms?\b|galleries|fieldhouse|campus|(?<!\d)[:\u02d0](?!\d)",
    re.I,
)
_CLOSED_RX = re.compile(r"\bclosed\b", re.I)
# "Thu to 8PM": a later closing time on some days, with the opening time left out.
_UNTIL_RX = re.compile(rf"(?<![\d:])(?:to|until|till)\s+{_TIME}(?![\w:])", re.I)


def _day_index(token: str) -> int:
    prefix = token.lower()[:3]
    return next(i for i, d in enumerate(DAYS) if d.startswith(prefix))


def _days_in(segment: str) -> list[int]:
    """Weekdays named in a segment, expanding ranges like 'Thu-Sat' and wrapping 'Fri-Mon'."""
    days: list[int] = []
    for m in _DAY_RX.finditer(segment):
        a = _day_index(m.group(1))
        if m.group(2):
            b = _day_index(m.group(2))
            span = range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)]
            days.extend(span)
        else:
            days.append(a)
    if re.search(r"\b(daily|every day|7 days)\b", segment, re.I):
        days.extend(range(7))
    return sorted(set(days))


def _minutes(hour: str, minute: Optional[str], ampm: Optional[str]) -> Optional[int]:
    h, m = int(hour), int(minute or 0)
    if m > 59 or h > 24:
        return None
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ampm.lower() == "pm" else 0)
    return h * 60 + m


def _ranges_in(segment: str) -> Optional[list[tuple[int, int]]]:
    """Time ranges in a segment, or None if a range is malformed."""
    text = re.sub(r"\bnoon\b", "12PM", segment, flags=re.I)
    text = re.sub(r"\bmidnight\b", "24:00", text, flags=re.I)
    out = []
    for m in _RANGE_RX.finditer(text):
        h1, m1, ap1, h2, m2, ap2 = m.groups()
        if not ap2 and h2 != "24":
            return None  # "10-5" with no AM/PM at all is too ambiguous
        if h2 == "24":
            end = 24 * 60
        else:
            end = _minutes(h2, m2, ap2)
        start = _minutes(h1, m1, ap1 or ap2)
        if start is None or end is None:
            return None
        if not ap1 and ap2 and start >= end:  # "11-2PM" means 11AM-2PM
            start = _minutes(h1, m1, "am")
        if start is None or start >= end:
            return None
        out.append((start, end))
    return out


def parse_hours(text: str) -> Optional[WeeklyHours]:
    """Weekly opening windows, or None when the text cannot be read with confidence."""
    if not text or not text.strip():
        return None
    text = text.replace("–", "-").replace("—", "-").replace("‐", "-")
    if _UNKNOWN_WORDS.search(_strip_closed_dates(text)) or _ONE_LETTER_DAY_RX.search(text):
        return None
    week: dict[int, list[tuple[int, int]]] = {}
    pending: list[int] = []
    closed: set[int] = set()
    for segment in re.split(r"[;,.]\s*", text):
        segment = segment.strip()
        if not segment:
            continue
        if _CLOSED_RX.search(segment):
            closed.update(_days_in(segment))  # dates and holidays name no weekday and are ignored
            continue
        days = _days_in(segment)
        ranges = _ranges_in(segment)
        if ranges is None:
            return None
        until = _UNTIL_RX.search(segment) if not ranges else None
        if until:
            end = 24 * 60 if until.group(1) == "24" else _minutes(*until.groups())
            if not days or end is None or not until.group(3) and end != 24 * 60:
                return None
            for d in days:  # extend the day's only window; with no window to extend, the opening time is unknown
                if len(week.get(d, ())) != 1 or week[d][0][0] >= end:
                    return None
                week[d] = [(week[d][0][0], end)]
            continue
        if not ranges:
            if days:
                pending.extend(days)  # "Tue," followed by "Thu-Sat 10AM-6PM"
            continue
        if days or pending:
            targets = sorted(set(days) | set(pending))
        else:
            targets = list(range(7))
        pending = []
        for d in targets:
            week[d] = list(ranges)  # a later mention overrides an earlier one
    if not week:
        return None
    for d in closed:
        week.pop(d, None)
    return {d: tuple(week[d]) for d in sorted(week)}


def _strip_closed_dates(text: str) -> str:
    """Drop 'closed ...' clauses before checking for month words: 'closed Dec 25' is fine, 'Apr-Sep 9-5' is not."""
    return " ".join(s for s in re.split(r"[;,.]\s*", text) if not _CLOSED_RX.search(s))


def windows_on(hours: Optional[WeeklyHours], weekday: int) -> Optional[tuple[tuple[int, int], ...]]:
    """Windows for one weekday: None = unknown (no constraint), () = closed all day."""
    if hours is None:
        return None
    return hours.get(weekday, ())


def describe(hours: Optional[WeeklyHours], weekday: int) -> str:
    w = windows_on(hours, weekday)
    if w is None:
        return "unknown"
    if not w:
        return "closed"
    return ", ".join(f"{_clock(a)}-{_clock(b)}" for a, b in w)


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
