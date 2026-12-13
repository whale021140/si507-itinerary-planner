"""Interest categories, visit durations and interest scores.

Each attraction gets a set of categories from keyword rules over three
fields, in decreasing trust:

1. its Wikidata types ("art museum", "urban park", ...)
2. the Wikivoyage heading it sits under ("Theaters", "Galleries", ...)
3. its name ("... Museum", "... Park")

In names, "park" counts only as the last word ("Grant Park"), because Chicago
neighbourhoods are called "... Park" ("Hyde Park Art Center" is not a park).
An attraction that no rule matches gets the category "other", so a user can
still choose to include it. The rules are simple and can still be wrong.

Interest weight of an attraction for a user = the highest weight (0 to 5) the
user gave to any of its categories. The planner values a stop at weight x hours
spent there (see catalog.py). An attraction with weight 0 is never planned.
"""

from __future__ import annotations

import re
from typing import Mapping

from .models import Attraction

# category -> keyword patterns (regular expressions, matched case-insensitively on word boundaries)
CATEGORY_RULES: dict[str, tuple[str, ...]] = {
    "museums": (r"museums?", r"science center", r"planetarium", r"aquarium", r"library"),
    "art": (r"art", r"arts", r"galler(?:y|ies)", r"sculptures?", r"murals?"),
    "architecture": (r"architecture", r"skyscrapers?", r"towers?", r"skyline", r"tower block", r"office building",
                     r"bank building", r"single-family detached home", r"house", r"building", r"buildings",
                     r"mansion", r"residence", r"station", r"campus", r"hotel"),
    "parks_nature": (r"parks?", r"urban park", r"gardens?", r"botanical", r"conservatory", r"beach(?:es)?",
                     r"zoo", r"nature", r"lakefront", r"state recreation area", r"trails?"),
    "history": (r"historic(?:al)?", r"history", r"memorial", r"monuments?", r"cemetery", r"landmarks?",
                r"church", r"church building", r"cathedral", r"basilica", r"shrine", r"synagogue", r"mosque",
                r"black metropolis", r"cultural (?:center|institute)", r"chinatown"),
    "performing_arts": (r"theat(?:er|re)s?", r"theatre building", r"music venue", r"concert hall", r"comedy",
                        r"symphony", r"opera", r"jazz", r"blues", r"performing arts", r"movie theater", r"cinema",
                        r"music", r"ballet", r"dance", r"thtr", r"auditorium"),
    "sports": (r"stadium", r"baseball", r"ballpark", r"sports?", r"arena", r"golf", r"bowl(?:ing)?", r"lanes",
               r"skating", r"rink", r"whirlyball", r"billiards"),
    "activities": (r"tours?", r"cruises?", r"boat", r"kayak", r"bikes?", r"cycling", r"pier", r"maze", r"funhouse",
                   r"cooking", r"markets?"),
    "events": (r"festivals?", r"events?", r"parade"),
}

OTHER = "other"  # no rule matched
CATEGORIES: tuple[str, ...] = (*CATEGORY_RULES, OTHER)

LABELS: dict[str, str] = {
    "museums": "Museums",
    "art": "Art and galleries",
    "architecture": "Architecture",
    "parks_nature": "Parks and nature",
    "history": "History and landmarks",
    "performing_arts": "Theater and music",
    "sports": "Sports",
    "activities": "Tours and activities",
    "events": "Events and festivals",
    "other": "Other attractions",
}

# Minutes spent at one attraction of each category (a show or a game takes longer than a facade).
DEFAULT_VISIT_MINUTES: dict[str, int] = {
    "museums": 120,
    "art": 75,
    "architecture": 30,
    "parks_nature": 60,
    "history": 40,
    "performing_arts": 150,
    "sports": 180,
    "activities": 90,
    "events": 120,
    "other": 45,
}
FALLBACK_VISIT_MINUTES = 45

# Festivals and events happen on particular dates, so they are shown but never planned.
UNPLANNABLE = frozenset({"events"})

def _compile(rules: dict[str, tuple[str, ...]]) -> dict[str, re.Pattern]:
    return {c: re.compile(r"\b(?:" + "|".join(p) + r")\b", re.I) for c, p in rules.items()}


_COMPILED = _compile(CATEGORY_RULES)
# Names: "park" only as the last word of the name.
_NAME_RULES = {c: tuple(r"parks?(?=\s*$)" if p == r"parks?" else p for p in pats) for c, pats in CATEGORY_RULES.items()}
_COMPILED_NAME = _compile(_NAME_RULES)


def categorize(a: Attraction) -> frozenset[str]:
    """Categories of one attraction from its Wikidata types, Wikivoyage section and name; {"other"} if none."""
    described = " | ".join([*a.types, a.section])
    found = {c for c, rx in _COMPILED.items() if rx.search(described)}
    found |= {c for c, rx in _COMPILED_NAME.items() if rx.search(a.name)}
    return frozenset(found) if found else frozenset({OTHER})


def visit_minutes(categories: frozenset[str], overrides: Mapping[str, int] | None = None) -> int:
    """Longest default visit among the categories (a museum that is also a building takes museum time)."""
    table = {**DEFAULT_VISIT_MINUTES, **(overrides or {})}
    return max((table[c] for c in categories), default=FALLBACK_VISIT_MINUTES)


def interest_score(categories: frozenset[str], weights: Mapping[str, float]) -> float:
    """Highest weight among the categories; 0 if none is weighted or the place is unplannable."""
    if categories & UNPLANNABLE:
        return 0.0
    return max((float(weights.get(c, 0)) for c in categories), default=0.0)
