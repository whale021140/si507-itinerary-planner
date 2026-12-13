"""When festivals happen, read from Wikivoyage's free text.

Festivals and events are not planned into a day: their dates move from year to
year and most have no coordinates. Instead the app lists the ones that may be on
in the month of the trip. The text only says things like "Last weekend of June",
"late July or early August" or "every August", so the result is a set of months,
and None when the text names no month at all (the app then says "check the site").

Rules, in the hours text and then the description:
- month names, full or three-letter ("June", "Aug"); a range "June-August" covers
  every month in between;
- holidays with a fixed month: St Patrick's Day (Mar), Memorial Day (May),
  Independence Day / Fourth of July (Jul), Labor Day (Sep), Halloween (Oct),
  Thanksgiving (Nov), Christmas (Dec);
- "summer" = June to August; "school year" or "year-round" = every month.
"May" counts only as a month, not as the verb ("May be crowded").
"""

from __future__ import annotations

import re
from typing import Optional

from .models import Attraction

MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December")
ALL_MONTHS = frozenset(range(1, 13))

_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|" \
         r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_NOT_VERB = r"(?!\s+(?:be|not|have|want|also|need|find|well|vary|seem|take|get|come)\b)"
_MONTH_RX = re.compile(rf"\b({_MONTH})\b{_NOT_VERB}(?:\s*(?:-|–|—|to|through)\s*({_MONTH})\b)?")
_HOLIDAYS = (
    (re.compile(r"\b(?:St\.?|Saint) Patrick'?s?\b", re.I), {3}),
    (re.compile(r"\bMemorial Day\b", re.I), {5}),
    (re.compile(r"\b(?:Independence Day|Fourth of July|4th of July)\b", re.I), {7}),
    (re.compile(r"\bLabor Day\b", re.I), {9}),
    (re.compile(r"\bHalloween\b", re.I), {10}),
    (re.compile(r"\bThanksgiving\b", re.I), {11}),
    (re.compile(r"\bChristmas\b", re.I), {12}),
    (re.compile(r"\bsummer\b", re.I), {6, 7, 8}),
    (re.compile(r"\b(?:school year|year[- ]round|all year|throughout the year)\b", re.I), set(ALL_MONTHS)),
)


def _month_number(token: str) -> int:
    return next(i for i, m in enumerate(MONTH_NAMES, 1) if m.lower().startswith(token.lower()[:3]))


def months_in(text: Optional[str]) -> set[int]:
    """Months named in one piece of text (empty set if none)."""
    if not text:
        return set()
    found: set[int] = set()
    for m in _MONTH_RX.finditer(text):
        a = _month_number(m.group(1))
        b = _month_number(m.group(2)) if m.group(2) else a
        span = range(a, b + 1) if a <= b else [*range(a, 13), *range(1, b + 1)]  # Nov-Feb wraps the year
        found.update(span)
    for rx, months in _HOLIDAYS:
        if rx.search(text):
            found.update(months)
    return found


def festival_months(a: Attraction) -> Optional[frozenset[int]]:
    """Months a festival may be on, from its hours text, else its description; None if neither names one."""
    for text in (a.hours, a.description):
        months = months_in(text)
        if months:
            return frozenset(months)
    return None
