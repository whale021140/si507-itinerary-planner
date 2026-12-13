"""Find an attraction when you do not know its exact name.

Travellers often know a place by a nickname ("the Bean"), an old name ("Sears Tower"),
a partial name ("art institute") or a misspelling ("Wrigly Field"). Matches are ranked in tiers:

0. the name is exactly the query;
1. the name contains the query ("art institute" -> Art Institute of Chicago);
2. every word of the query starts a word of the name ("art inst");
3. the name is close in spelling (difflib similarity >= 0.85 on the whole name, or on average
   between each query word and its closest word in the name: "wrigly field" -> Wrigley Field);
4. every word of the query appears in the description or Wikidata types
   ("bean" -> Millennium Park, whose description mentions Cloud Gate, "the Bean").

Names are compared after normalize_name() (case, accents, punctuation and a leading "the" ignored).
Within a tier, closer spellings come first, then names A-Z.
"""

from __future__ import annotations

import difflib

from dataclasses import dataclass
from typing import Iterable

from .models import Attraction, normalize_name

FUZZY_MIN = 0.85
WHY = ("exact name", "name contains it", "name starts with these words", "similar name",
       "mentioned in its description")


@dataclass(frozen=True)
class Match:
    attraction: Attraction
    tier: int  # 0 (exact) .. 4 (description only)
    similarity: float

    @property
    def why(self) -> str:
        return WHY[self.tier]


def _words(text: str) -> list[str]:
    return normalize_name(text).split()


def match(a: Attraction, query: str) -> Match | None:
    """How a single attraction matches the query, or None."""
    q = normalize_name(query)
    if not q:
        return None
    name = normalize_name(a.name)
    q_words, n_words = q.split(), name.split()
    sim = difflib.SequenceMatcher(None, q, name).ratio()
    if q == name:
        return Match(a, 0, 1.0)
    if q in name:
        return Match(a, 1, sim)
    if all(any(w.startswith(qw) for w in n_words) for qw in q_words):
        return Match(a, 2, sim)
    # Misspellings: each query word against its closest word in the name, averaged
    word_sim = sum(max(difflib.SequenceMatcher(None, qw, w).ratio() for w in n_words) for qw in q_words) / len(q_words)
    if sim >= FUZZY_MIN or word_sim >= FUZZY_MIN:
        return Match(a, 3, max(sim, word_sim))
    about = set(_words(a.description + " " + " ".join(a.types)))
    if all(qw in about for qw in q_words if len(qw) > 2) and any(len(qw) > 2 for qw in q_words):
        return Match(a, 4, sim)
    return None


def search(attractions: Iterable[Attraction], query: str, limit: int = 8) -> list[Match]:
    """Best matches first (see the module docstring for the tiers)."""
    found = [m for a in attractions if (m := match(a, query)) is not None]
    found.sort(key=lambda m: (m.tier, -m.similarity, m.attraction.name))
    return found[:limit]


