"""Read attraction listings from Wikivoyage.

A large city on Wikivoyage is split into district articles ("Chicago/Loop",
"Chicago/Near North", ...). Each district lists places as templates:

    {{see | name=Art Institute of Chicago | lat=41.8794 | long=-87.6239
          | wikidata=Q239303 | hours=... | price=... | content=... }}

We keep "see" and "do" listings (and generic {{listing}} with type=see/do).
Eat, drink, buy and sleep listings are not attractions and are skipped.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Iterable

import mwparserfromhell

from .http import Fetcher
from .models import LISTING_KINDS, Attraction, normalize_name, parse_coord

API = "https://en.wikivoyage.org/w/api.php"


# ---------------------------------------------------------------- fetching

def api_url(params: dict) -> str:
    return API + "?" + urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})


def district_titles(city: str, get: Fetcher) -> list[str]:
    """Article titles to read for `city`: its district articles if it has any, else the city article.

    Redirects are excluded, so "Chicago/Lakeview" (a redirect) is not read twice.
    """
    url = api_url({"action": "query", "list": "allpages", "apprefix": f"{city}/",
                   "apnamespace": "0", "apfilterredir": "nonredirects", "aplimit": "500"})
    data = json.loads(get(url))
    titles = sorted(p["title"] for p in data.get("query", {}).get("allpages", []))
    return titles or [city]


def page_wikitext(title: str, get: Fetcher) -> str:
    data = json.loads(get(api_url({"action": "parse", "page": title, "prop": "wikitext", "redirects": "1"})))
    if "error" in data:
        raise LookupError(f"Wikivoyage page {title!r}: {data['error'].get('info', data['error'])}")
    return data["parse"]["wikitext"]


# ---------------------------------------------------------------- parsing

def _clean(value: str) -> str:
    """Wikitext field -> plain text (links and bold/italics stripped, whitespace collapsed)."""
    text = mwparserfromhell.parse(value).strip_code(normalize=True, collapse=True)
    return re.sub(r"\s+", " ", text).strip()


def _param(tpl, name: str) -> str:
    return str(tpl.get(name).value).strip() if tpl.has(name) else ""


def _listing_kind(tpl) -> str | None:
    name = str(tpl.name).strip().lower()
    if name in LISTING_KINDS:
        return name
    if name == "listing":
        kind = _param(tpl, "type").lower()
        return kind if kind in LISTING_KINDS else None
    return None


def parse_listings(wikitext: str, district: str) -> list[Attraction]:
    """All see/do listings in one article, in page order.

    `section` is the nearest heading above the listing (e.g. "Museums and
    galleries" under "See"). A listing without a usable name is skipped.
    Coordinates that are missing, malformed or out of range become None.
    """
    code = mwparserfromhell.parse(wikitext)
    out: list[Attraction] = []
    section = ""
    for node in code.nodes:
        if isinstance(node, mwparserfromhell.nodes.Heading):
            section = _clean(str(node.title))
            continue
        if not isinstance(node, mwparserfromhell.nodes.Template):
            continue
        kind = _listing_kind(node)
        if kind is None:
            continue
        name = _clean(_param(node, "name"))
        if not name:
            continue
        lat = parse_coord(_param(node, "lat"), -90, 90)
        lon = parse_coord(_param(node, "long"), -180, 180)
        if lat is None or lon is None:
            lat = lon = None
        qid = _param(node, "wikidata").upper()
        out.append(
            Attraction(
                name=name,
                kind=kind,
                district=district,
                section=section,
                lat=lat,
                lon=lon,
                wikidata=qid if re.fullmatch(r"Q\d+", qid) else None,
                hours=_clean(_param(node, "hours")),
                price=_clean(_param(node, "price")),
                url=_param(node, "url"),
                description=_clean(_param(node, "content")),
            )
        )
    return out


def deduplicate(attractions: Iterable[Attraction]) -> tuple[list[Attraction], int]:
    """Merge listings of the same place (same Wikidata id, else same normalized name).

    The first occurrence wins; later ones only fill fields the first one left
    empty (coordinates, Wikidata id, hours, price, url, description).
    Returns (unique attractions in first-seen order, number merged away).
    """
    entries: list[Attraction] = []
    by_qid: dict[str, int] = {}
    by_name: dict[str, int] = {}
    merged = 0
    for a in attractions:
        name_key = normalize_name(a.name)
        idx = by_qid.get(a.wikidata) if a.wikidata else None
        if idx is None and name_key in by_name:
            cand = by_name[name_key]
            # Same name but two different Wikidata ids = two different places; do not merge.
            if not (a.wikidata and entries[cand].wikidata and entries[cand].wikidata != a.wikidata):
                idx = cand
        if idx is None:
            entries.append(a)
            idx = len(entries) - 1
        else:
            merged += 1
            first = entries[idx]
            fills = {}
            if not first.has_coords and a.has_coords:
                fills.update(lat=a.lat, lon=a.lon)
            for f in ("wikidata", "hours", "price", "url", "description"):
                if not getattr(first, f) and getattr(a, f):
                    fills[f] = getattr(a, f)
            if fills:
                entries[idx] = first.with_updates(**fills)
        current = entries[idx]
        if current.wikidata:
            by_qid.setdefault(current.wikidata, idx)
        by_name.setdefault(name_key, idx)
    return entries, merged
