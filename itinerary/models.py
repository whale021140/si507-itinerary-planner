"""Domain objects."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Optional

LISTING_KINDS = ("see", "do")


def parse_coord(text: str, low: float, high: float) -> Optional[float]:
    """Parse a latitude or longitude string. Returns None if blank, malformed or out of range."""
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if value != value or not (low <= value <= high):  # NaN or out of range
        return None
    return value


def normalize_name(name: str) -> str:
    """Key for matching the same place across pages: case-, accent- and punctuation-insensitive."""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"^the\s+", "", text.strip().lower())
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


@dataclass(frozen=True)
class Attraction:
    """One place a traveler can visit, from a Wikivoyage "see" or "do" listing.

    Invariants (checked in __post_init__):
    - name is non-empty after stripping
    - kind is "see" or "do"
    - lat and lon are both set or both None, and within valid ranges
    - wikidata is None or looks like "Q<digits>"
    """

    name: str
    kind: str
    district: str
    section: str = ""  # the sub-heading the listing sits under, e.g. "Museums and galleries"
    lat: Optional[float] = None
    lon: Optional[float] = None
    wikidata: Optional[str] = None
    hours: str = ""
    price: str = ""
    url: str = ""
    description: str = ""
    types: tuple[str, ...] = field(default=())  # Wikidata "instance of" labels, filled by enrichment

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("attraction name must be non-empty")
        if self.kind not in LISTING_KINDS:
            raise ValueError(f"kind must be one of {LISTING_KINDS}, got {self.kind!r}")
        if (self.lat is None) != (self.lon is None):
            raise ValueError(f"{self.name}: lat and lon must both be set or both be missing")
        if self.lat is not None and not (-90 <= self.lat <= 90 and -180 <= self.lon <= 180):
            raise ValueError(f"{self.name}: coordinates out of range")
        if self.wikidata is not None and not re.fullmatch(r"Q\d+", self.wikidata):
            raise ValueError(f"{self.name}: bad Wikidata id {self.wikidata!r}")

    @property
    def has_coords(self) -> bool:
        return self.lat is not None

    @property
    def key(self) -> str:
        """Identity used for de-duplication: the Wikidata id when present, else the normalized name."""
        return self.wikidata or "name:" + normalize_name(self.name)

    def with_updates(self, **changes) -> "Attraction":
        return replace(self, **changes)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "district": self.district,
            "section": self.section,
            "lat": self.lat,
            "lon": self.lon,
            "wikidata": self.wikidata,
            "hours": self.hours,
            "price": self.price,
            "url": self.url,
            "description": self.description,
            "types": list(self.types),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Attraction":
        d = dict(d)
        d["types"] = tuple(d.get("types", ()))
        return cls(**d)
